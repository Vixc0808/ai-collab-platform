from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from app.db import init_storage, session
from app.local_worker import start_local_worker
from app.media_workflows import (
    WorkflowError,
    discover_tools,
    execute_media_action,
    format_srt,
    parse_srt,
    validate_srt_cues,
)
from app.services import (
    create_task,
    get_task,
    list_chat_messages,
    list_roles,
    transition_task,
)


class MediaWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._old_env = os.environ.get("AI_COLLAB_DATA_DIR")
        os.environ["AI_COLLAB_DATA_DIR"] = self._tmp.name
        init_storage()
        self.tools = discover_tools()

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("AI_COLLAB_DATA_DIR", None)
        else:
            os.environ["AI_COLLAB_DATA_DIR"] = self._old_env
        self._tmp.cleanup()

    def _make_video(self) -> Path:
        ffmpeg = self.tools["ffmpeg"]["path"]
        if not ffmpeg:
            self.skipTest("ffmpeg 不可用")
        output = self.root / "sample.mp4"
        subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=0x2f5f9f:s=160x90:r=25:d=2.4",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2.4",
                "-af", "volume=enable='between(t,0.7,1.5)':volume=0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(output),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return output

    def _make_image(self) -> Path:
        ffmpeg = self.tools["ffmpeg"]["path"]
        if not ffmpeg:
            self.skipTest("ffmpeg 不可用")
        output = self.root / "sample.png"
        subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "color=c=orange:s=320x240:d=1",
                "-frames:v", "1", str(output),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        return output

    def _wait_run(self, run_id: int) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            with session() as conn:
                row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            if row is not None and row["status"] not in {"queued", "running"}:
                return dict(row)
            time.sleep(0.05)
        self.fail("本地工作流运行超时")

    def test_srt_parse_format_and_validation(self) -> None:
        text = "1\n00:00:00,500 --> 00:00:02,000\n第一句\n\n2\n00:00:01,800 --> 00:00:04,000\n第二句特别长特别长特别长特别长特别长\n"
        cues = parse_srt(text)
        self.assertEqual(2, len(cues))
        self.assertEqual(0.5, cues[0]["start"])
        self.assertIn("第二句", format_srt(cues))
        report = validate_srt_cues(cues, max_chars=10)
        self.assertTrue(report["ok"])
        self.assertTrue(any("重叠" in item for item in report["warnings"]))
        self.assertTrue(any("超过建议上限" in item for item in report["warnings"]))

    def test_real_video_probe_rough_cut_lossless_and_refine_handoff(self) -> None:
        video = self._make_video()
        out = self.root / "video_out"
        probe = execute_media_action("video_edit", "probe", video, out, execute=True)
        self.assertTrue(probe["ok"])
        self.assertTrue(Path(probe["outputs"][0]).exists())
        rough = execute_media_action(
            "video_edit", "rough-cut", video, out,
            params={"mode": "silence", "noise_db": -30, "min_silence": 0.35, "min_clip": 0.2},
            execute=True,
        )
        self.assertEqual("executed", rough["status"])
        self.assertGreater(rough["details"]["removed_seconds"], 0.2)
        self.assertTrue(any(path.endswith(".mp4") and Path(path).exists() for path in rough["outputs"]))
        lossless = execute_media_action(
            "video_edit", "lossless-cut", video, out,
            params={"start": "00:00:00.3", "end": "00:00:01.3"}, execute=True,
        )
        self.assertEqual("executed", lossless["status"])
        self.assertTrue(any(path.endswith("_copy_300_1300.mp4") for path in lossless["outputs"]))
        handoff = execute_media_action(
            "video_edit", "refine-handoff", video, out,
            params={"clips": "0-0.7,1.5-2.4"}, execute=True,
        )
        self.assertEqual("executed", handoff["status"])
        self.assertTrue(any(path.endswith("rough_timeline.edl") for path in handoff["outputs"]))
        if self.tools["losslesscut"]["available"]:
            self.assertTrue(handoff["details"]["editors"]["losslesscut"]["available"])
            self.assertIn("LosslessCut", handoff["details"]["editors"]["losslesscut"]["command"])

    def test_auto_editor_cuts_and_exports_shotcut(self) -> None:
        if not self.tools["auto_editor"]["available"]:
            self.skipTest("auto-editor 不可用")
        video = self._make_video()
        out = self.root / "auto_editor_out"
        preview = execute_media_action(
            "video_edit", "auto-cut", video, out,
            params={"edit": "audio", "margin": "0.1s", "smooth": "0.1s,0.05s", "export": ""},
            execute=False,
        )
        self.assertEqual("planned", preview["status"])
        executed = execute_media_action(
            "video_edit", "auto-cut", video, out,
            params={"edit": "audio", "margin": "0.1s", "smooth": "0.1s,0.05s", "export": "shotcut"},
            execute=True,
        )
        self.assertEqual("executed", executed["status"])
        self.assertTrue(any(path.endswith("_auto_cut.mp4") and Path(path).exists() for path in executed["outputs"]))
        self.assertTrue(any(path.endswith("_shotcut.mlt") and Path(path).exists() for path in executed["outputs"]))

    def test_subtitle_validate_glossary_dub_plan_and_mux(self) -> None:
        if not self.tools["ffmpeg"]["path"]:
            self.skipTest("ffmpeg 不可用")
        video = self._make_video()
        srt = self.root / "sample.srt"
        srt.write_text(
            "1\n00:00:00,200 --> 00:00:01,000\n欢迎来到艾可拉布\n\n2\n00:00:01,100 --> 00:00:02,200\n这是第二句字幕\n",
            encoding="utf-8",
        )
        glossary = self.root / "glossary.txt"
        glossary.write_text("艾可拉布=AI协作台\n", encoding="utf-8")
        out = self.root / "subtitle_out"
        validate = execute_media_action("subtitle_workflow", "validate", srt, out, execute=True)
        self.assertTrue(validate["ok"])
        reviewed = execute_media_action(
            "subtitle_workflow", "apply-glossary", srt, out,
            params={"glossary": str(glossary)}, execute=True,
        )
        reviewed_srt = next(Path(item) for item in reviewed["outputs"] if item.endswith("_reviewed.srt"))
        self.assertIn("AI协作台", reviewed_srt.read_text(encoding="utf-8"))
        dub = execute_media_action("subtitle_workflow", "dub-plan", srt, out, execute=True)
        self.assertEqual(2, dub["details"]["segments"].__len__())
        mux = execute_media_action(
            "subtitle_workflow", "mux-subtitle", video, out,
            params={"subtitle_path": str(srt), "mode": "soft"}, execute=True,
        )
        self.assertEqual("executed", mux["status"])
        self.assertTrue(any(path.endswith("_subtitled.mp4") and Path(path).exists() for path in mux["outputs"]))

    def test_local_system_tts_is_offline_and_produces_timeline(self) -> None:
        if not self.tools["system_speech"]["available"]:
            self.skipTest("Windows System.Speech 不可用")
        srt = self.root / "tts.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好，这是本地配音测试。\n", encoding="utf-8")
        out = self.root / "tts_out"
        try:
            preview = execute_media_action("subtitle_workflow", "tts", srt, out, execute=False)
        except WorkflowError as exc:
            if exc.code in {"tts_voice_missing", "tts_unavailable"}:
                self.skipTest(exc.message)
            raise
        self.assertEqual("planned", preview["status"])
        self.assertFalse(preview["details"]["voice_clone"])
        executed = execute_media_action("subtitle_workflow", "tts", srt, out, execute=True)
        self.assertEqual("executed", executed["status"])
        self.assertTrue(any(path.endswith("dub_timeline.wav") and Path(path).exists() for path in executed["outputs"]))

    def test_image_convert_and_optional_dependency_plans(self) -> None:
        image = self._make_image()
        out = self.root / "image_out"
        converted = execute_media_action(
            "image_post", "convert", image, out,
            params={"format": "jpg", "width": 160, "height": 120, "fit": "cover", "quality": 85},
            execute=True,
        )
        self.assertEqual("executed", converted["status"])
        self.assertTrue(any(path.endswith("_post.jpg") and Path(path).exists() for path in converted["outputs"]))
        remove_preview = execute_media_action("image_post", "remove-bg", image, out, execute=False)
        self.assertEqual("planned", remove_preview["status"])
        if self.tools["rembg"]["available"]:
            removed = execute_media_action("image_post", "remove-bg", image, out, execute=True)
            self.assertEqual("executed", removed["status"])
            nobg = next(Path(item) for item in removed["outputs"] if item.endswith("_nobg.png"))
            self.assertTrue(nobg.exists())
            from PIL import Image  # type: ignore

            with Image.open(nobg) as result_image:
                self.assertEqual("RGBA", result_image.mode)
                self.assertEqual((320, 240), result_image.size)
        if not self.tools["upscayl"]["available"]:
            upscale_preview = execute_media_action("image_post", "upscale", image, out, execute=False)
            self.assertEqual("planned", upscale_preview["status"])
            self.assertIn("Upscayl", upscale_preview["summary"])

    def test_blender_inspect_and_render_copy(self) -> None:
        blender = self.tools["blender"]["path"]
        if not blender:
            self.skipTest("Blender 不可用")
        inspect = execute_media_action("blender_task", "inspect", None, self.root / "blender_inspect", execute=True)
        self.assertEqual("executed", inspect["status"])
        blend = self.root / "cube.blend"
        expr = f"import bpy; bpy.ops.wm.save_as_mainfile(filepath={str(blend)!r})"
        subprocess.run(
            [blender, "-b", "--factory-startup", "--python-expr", expr],
            check=True, capture_output=True, timeout=120,
        )
        out = self.root / "blender_out"
        rendered = execute_media_action(
            "blender_task", "render-views", blend, out,
            params={"resolution": 256, "samples": 1}, execute=True,
        )
        self.assertEqual("executed", rendered["status"])
        renders = list(out.glob("view_*.png"))
        self.assertEqual(5, len(renders))
        self.assertTrue(all(path.stat().st_size > 0 for path in renders))
        self.assertTrue((out / "cube_workcopy.blend").exists())

    def test_local_worker_dry_run_then_delivery_updates_task_and_trace(self) -> None:
        video = self._make_video()
        paths = init_storage()
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            task_id = create_task(
                conn,
                {
                    "title": "本地工作流测试",
                    "description": "在副本上测试探测与无损切段",
                    "template_key": "video_edit",
                    "owner_role_id": by_key["codex"]["id"],
                },
            )
            for action in ("submit", "dispatch", "start"):
                transition_task(conn, task_id, action)
        dry_run = start_local_worker(
            paths, task_id, action="probe", input_path=str(video), execute=False
        )
        dry_run_row = self._wait_run(int(dry_run["run_id"]))
        self.assertEqual("succeeded", dry_run_row["status"])
        with session() as conn:
            task = get_task(conn, task_id)
            notes = list_chat_messages(conn, limit=20)
        self.assertEqual("in_progress", task["status"])
        self.assertTrue(any(item["kind"] == "task_note" for item in notes))

        actual = start_local_worker(
            paths,
            task_id,
            action="lossless-cut",
            input_path=str(video),
            params={"start": "0", "end": "1"},
            execute=True,
        )
        actual_row = self._wait_run(int(actual["run_id"]))
        self.assertEqual("succeeded", actual_row["status"])
        with session() as conn:
            task = get_task(conn, task_id)
            messages = list_chat_messages(conn, limit=30)
            trace = conn.execute(
                "SELECT * FROM trace_spans WHERE run_id = ? AND name = 'lossless-cut'",
                (int(actual["run_id"]),),
            ).fetchone()
        self.assertEqual("pending_review", task["status"])
        self.assertTrue(any(item["kind"] == "local_lossless-cut" for item in task["artifacts"]))
        self.assertTrue(any(item["kind"] == "task_delivery" for item in messages))
        self.assertIsNotNone(trace)
        self.assertEqual("completed", trace["status"])
        self.assertGreater(trace["duration_ms"], 0)

    def test_local_worker_rejects_non_media_template_and_non_in_progress(self) -> None:
        paths = init_storage()
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            text_task = create_task(
                conn,
                {"title": "普通任务", "description": "不是媒体模板", "owner_role_id": by_key["codex"]["id"]},
            )
            video_task = create_task(
                conn,
                {"title": "视频任务", "description": "还没开始", "template_key": "video_edit", "owner_role_id": by_key["codex"]["id"]},
            )
        with self.assertRaises(ValueError):
            start_local_worker(paths, text_task, action="probe", execute=False)
        with self.assertRaises(ValueError):
            start_local_worker(paths, video_task, action="probe", execute=False)


if __name__ == "__main__":
    unittest.main()
