(function () {
  const roles = window.TEAM_ROLES || [];
  const roleByKey = Object.fromEntries(roles.map(role => [role.key, role]));
  const roleByName = Object.fromEntries(roles.map(role => [role.name.toLowerCase(), role]));
  const allMention = {
    key: 'all',
    name: '所有人',
    role_title: '一次点名六位同事',
    handle: '@所有人',
    avatar: '/static/avatars/all.svg',
    accent: '#facc15',
    is_all: true
  };
  const mentionDirectory = [allMention, ...roles];
  const feed = document.getElementById('chatFeed');
  const emptyState = document.getElementById('emptyState');
  const input = document.getElementById('messageInput');
  const sendButton = document.getElementById('sendButton');
  const mentionMenu = document.getElementById('mentionMenu');
  const mentionStatus = document.getElementById('mentionStatus');

  const messageCache = new Map();
  const pendingJobs = new Map();
  let lastId = 0;
  let mentionStart = -1;
  let mentionItems = [];
  let mentionIndex = 0;
  let composing = false;
  let polling = false;

  function escapeRegex(text) {
    return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  function formatTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso || '';
    return date.toLocaleTimeString('zh-CN', {hour: '2-digit', minute: '2-digit'});
  }

  function avatarForSender(sender) {
    if (!sender || sender === '老板') return '/static/avatars/boss.svg';
    const role = roleByName[sender.toLowerCase()];
    return role ? role.avatar : '/static/avatars/official/platform_dispatcher.png';
  }

  function highlightMentions(text) {
    const fragment = document.createDocumentFragment();
    if (!roles.length) {
      fragment.append(document.createTextNode(text));
      return fragment;
    }
    const names = mentionDirectory.map(role => role.name).sort((a, b) => b.length - a.length).map(escapeRegex);
    const pattern = new RegExp('(@(?:' + names.join('|') + '))', 'gi');
    let last = 0;
    text.replace(pattern, (match, _group, offset) => {
      if (offset > last) fragment.append(document.createTextNode(text.slice(last, offset)));
      const span = document.createElement('span');
      span.className = 'inline-mention';
      span.textContent = match;
      fragment.append(span);
      last = offset + match.length;
      return match;
    });
    if (last < text.length) fragment.append(document.createTextNode(text.slice(last)));
    return fragment;
  }

  function buildMessageRow(message) {
    const mine = (message.sender || '老板') === '老板';
    const row = document.createElement('div');
    const notice = message.kind === 'agent_error' || message.kind === 'notice';
    row.className = 'message-row ' + (mine ? 'message-row--mine' : 'message-row--other') + (notice ? ' message-row--notice' : '');
    row.dataset.id = String(message.id);

    const avatar = document.createElement('img');
    avatar.className = 'message-avatar';
    avatar.src = avatarForSender(message.sender);
    avatar.alt = (message.sender || '老板') + ' 头像';

    const body = document.createElement('div');
    body.className = 'message-body';
    const meta = document.createElement('div');
    meta.className = 'message-meta';
    meta.textContent = (message.sender || '老板') + ' · ' + formatTime(message.created_at);
    const bubble = document.createElement('div');
    bubble.className = 'message-bubble';
    bubble.append(highlightMentions(message.content || ''));
    body.append(meta, bubble);

    if (Array.isArray(message.mentions) && message.mentions.length) {
      const mentionRow = document.createElement('div');
      mentionRow.className = 'message-mentions';
      if (roles.length > 0 && message.mentions.length === roles.length) {
        const chip = document.createElement('span');
        chip.className = 'mention-chip mention-chip-all';
        chip.title = message.mentions.map(role => '@' + role.name).join(' ');
        const img = document.createElement('img');
        img.src = allMention.avatar;
        img.alt = '';
        chip.append(img, document.createTextNode('@所有人（' + roles.length + ' 位）'));
        mentionRow.append(chip);
      } else {
        message.mentions.forEach(role => {
          const chip = document.createElement('span');
          chip.className = 'mention-chip';
          const img = document.createElement('img');
          img.src = role.avatar || '/static/avatars/platform_dispatcher.svg';
          img.alt = '';
          chip.append(img, document.createTextNode('@' + role.name));
          mentionRow.append(chip);
        });
      }
      const convert = document.createElement('button');
      convert.type = 'button';
      convert.className = 'convert-task-btn';
      convert.textContent = '转成任务卡';
      convert.addEventListener('click', () => convertToTask(message.id));
      mentionRow.append(convert);
      body.append(mentionRow);
    }

    if (message.related_task_id) {
      const taskRow = document.createElement('div');
      taskRow.className = 'message-mentions';
      const link = document.createElement('a');
      link.className = 'convert-task-btn task-link-btn';
      link.href = message.task_url || ('/tasks/' + message.related_task_id);
      link.textContent = '查看任务卡 #' + message.related_task_id + ' →';
      taskRow.append(link);
      body.append(taskRow);
    }

    row.append(avatar, body);
    return row;
  }

  function removePending(jobId) {
    const key = String(jobId);
    const entry = pendingJobs.get(key);
    if (!entry) return;
    entry.row.remove();
    pendingJobs.delete(key);
  }

  function appendPending(job) {
    if (!job || job.id === undefined || job.id === null) return;
    const key = String(job.id);
    if (pendingJobs.has(key)) return;
    const role = roleByKey[job.role_key] || {
      name: job.role_name || job.sender || '同事',
      avatar: job.avatar || '/static/avatars/official/platform_dispatcher.png'
    };
    const row = document.createElement('div');
    row.className = 'message-row message-row--other message-row--pending';
    row.dataset.jobId = key;

    const avatar = document.createElement('img');
    avatar.className = 'message-avatar';
    avatar.src = role.avatar;
    avatar.alt = role.name + ' 头像';

    const body = document.createElement('div');
    body.className = 'message-body';
    const meta = document.createElement('div');
    meta.className = 'message-meta';
    meta.textContent = role.name;
    const bubble = document.createElement('div');
    bubble.className = 'message-bubble typing-bubble';
    bubble.setAttribute('aria-label', role.name + ' 正在回复');
    for (let i = 0; i < 3; i += 1) {
      const dot = document.createElement('span');
      dot.className = 'typing-dot';
      bubble.append(dot);
    }
    body.append(meta, bubble);
    row.append(avatar, body);
    pendingJobs.set(key, {job, row});
    if (emptyState) emptyState.hidden = true;
    feed.append(row);
    requestAnimationFrame(() => { feed.scrollTop = feed.scrollHeight; });
  }

  function reconcilePending(activeJobs) {
    const active = Array.isArray(activeJobs) ? activeJobs : [];
    const activeIds = new Set(active.map(job => String(job.id)));
    Array.from(pendingJobs.keys()).forEach(key => {
      if (!activeIds.has(key)) removePending(key);
    });
    active.forEach(appendPending);
  }

  function appendMessage(message, shouldScroll = true) {
    if (!message || messageCache.has(message.id)) return;
    messageCache.set(message.id, message);
    if (message.kind === 'agent_reply' && message.sender) {
      const role = roleByName[message.sender.toLowerCase()];
      const pending = role
        ? Array.from(pendingJobs.entries()).find(([, entry]) => entry.job.role_key === role.key)
        : null;
      if (pending) removePending(pending[0]);
    }
    if (emptyState) emptyState.hidden = true;
    feed.append(buildMessageRow(message));
    lastId = Math.max(lastId, Number(message.id) || 0);
    if (shouldScroll) {
      requestAnimationFrame(() => { feed.scrollTop = feed.scrollHeight; });
    }
  }

  function initMessages() {
    const initial = Array.isArray(window.INITIAL_MESSAGES) ? window.INITIAL_MESSAGES : [];
    initial.forEach(message => appendMessage(message, false));
    const initialJobs = Array.isArray(window.INITIAL_JOBS) ? window.INITIAL_JOBS : [];
    initialJobs.forEach(appendPending);
    if (initial.length) {
      if (emptyState) emptyState.hidden = true;
      requestAnimationFrame(() => { feed.scrollTop = feed.scrollHeight; });
    } else if (emptyState) {
      emptyState.hidden = initialJobs.length > 0;
    }
  }

  function detectMentionKeys(content) {
    if (/@所有人/i.test(content)) return roles.map(role => role.key);
    return roles
      .filter(role => new RegExp('@' + escapeRegex(role.name), 'i').test(content))
      .map(role => role.key);
  }

  function updateMentionStatus() {
    if (/@所有人/i.test(input.value)) {
      mentionStatus.textContent = '将点名：@所有人（' + roles.length + ' 位）';
      return;
    }
    const selected = detectMentionKeys(input.value).map(key => roleByKey[key]).filter(Boolean);
    mentionStatus.textContent = selected.length
      ? '将点名：' + selected.map(role => role.handle).join(' ')
      : '未点名';
  }

  function updateRoleCounts(mentions) {
    (mentions || []).forEach(role => {
      const badge = document.querySelector('.member-card[data-role-key="' + role.key + '"] .member-count');
      if (badge) badge.textContent = String((Number(badge.textContent) || 0) + 1);
    });
  }

  function autoResize() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 140) + 'px';
  }

  function getMentionContext() {
    const pos = input.selectionStart ?? input.value.length;
    const before = input.value.slice(0, pos);
    const at = before.lastIndexOf('@');
    if (at < 0) return null;
    const query = before.slice(at + 1);
    if (query.length > 18 || query.includes('\n') || /[，。！？,.!?;；:：]/.test(query)) return null;
    return {start: at, end: pos, query};
  }

  function closeMentionMenu() {
    mentionMenu.hidden = true;
    mentionMenu.innerHTML = '';
    mentionStart = -1;
    mentionItems = [];
    mentionIndex = 0;
  }

  function renderMentionMenu() {
    mentionMenu.innerHTML = '';
    if (!mentionItems.length) {
      const empty = document.createElement('div');
      empty.className = 'mention-empty';
      empty.textContent = '没有匹配的同事';
      mentionMenu.append(empty);
      return;
    }
    mentionItems.forEach((role, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'mention-item' + (role.is_all ? ' mention-item-all' : '') + (index === mentionIndex ? ' active' : '');
      button.setAttribute('role', 'option');
      button.addEventListener('mousedown', event => event.preventDefault());
      button.addEventListener('click', () => selectMention(role));

      const img = document.createElement('img');
      img.src = role.avatar;
      img.alt = '';
      const copy = document.createElement('span');
      copy.className = 'mention-copy';
      const strong = document.createElement('strong');
      strong.textContent = role.name;
      const small = document.createElement('small');
      small.textContent = role.role_title;
      copy.append(strong, small);
      const at = document.createElement('span');
      at.className = 'mention-at';
      at.textContent = role.handle;
      button.append(img, copy, at);
      mentionMenu.append(button);
    });
  }

  function updateMentionMenu() {
    const context = getMentionContext();
    if (!context) {
      closeMentionMenu();
      return;
    }
    const query = context.query.toLowerCase();
    const items = mentionDirectory.filter(role => {
      if (!query) return true;
      return role.name.toLowerCase().includes(query)
        || role.role_title.toLowerCase().includes(query)
        || role.key.toLowerCase().includes(query)
        || ('@' + role.name.toLowerCase()).includes(query);
    }).slice(0, 8);
    if (!items.length) {
      closeMentionMenu();
      return;
    }
    mentionStart = context.start;
    mentionItems = items;
    if (mentionIndex >= mentionItems.length) mentionIndex = 0;
    renderMentionMenu();
    mentionMenu.hidden = false;
  }

  function selectMention(role) {
    const pos = input.selectionStart ?? input.value.length;
    const insert = '@' + role.name + ' ';
    let cursor;
    if (mentionStart >= 0 && mentionStart <= pos) {
      input.value = input.value.slice(0, mentionStart) + insert + input.value.slice(pos);
      cursor = mentionStart + insert.length;
    } else {
      const before = input.value.slice(0, pos);
      const prefix = before && !/\s$/.test(before) ? ' ' : '';
      input.value = before + prefix + insert + input.value.slice(pos);
      cursor = (before + prefix + insert).length;
    }
    closeMentionMenu();
    input.focus();
    input.setSelectionRange(cursor, cursor);
    autoResize();
    updateMentionStatus();
  }

  function mentionRole(key) {
    const role = roleByKey[key];
    if (!role) return;
    closeMentionMenu();
    selectMention(role);
  }

  function mentionAll() {
    closeMentionMenu();
    selectMention(allMention);
  }

  function useStarter(text) {
    input.value = text + ' ';
    closeMentionMenu();
    input.focus();
    const end = input.value.length;
    input.setSelectionRange(end, end);
    autoResize();
    updateMentionStatus();
  }

  async function sendMessage() {
    const content = input.value.trim();
    if (!content) {
      input.focus();
      return;
    }
    const mentions = detectMentionKeys(content);
    let confirmedMulti = false;
    if (mentions.length >= 3) {
      const confirmed = await openAppConfirm({
        title: '呼叫 ' + mentions.length + ' 位同事？',
        message: '他们会各自回复一次，可能消耗对应模型额度。',
        confirmText: '呼叫',
        cancelText: '再想想'
      });
      if (!confirmed) {
        input.focus();
        return;
      }
      confirmedMulti = true;
    }
    sendButton.disabled = true;
    const response = await postJson('/api/chat/messages', {
      content,
      mentions,
      sender: '老板',
      confirm_multi: confirmedMulti
    });
    sendButton.disabled = false;
    if (!response.ok) {
      showToast(response.data.detail || '发送失败', true);
      return;
    }
    const message = response.data.message;
    appendMessage(message, true);
    updateRoleCounts(message.mentions || []);
    (response.data.jobs || []).forEach(appendPending);
    input.value = '';
    autoResize();
    updateMentionStatus();
    closeMentionMenu();
    input.focus();
  }

  function convertToTask(messageId) {
    const message = messageCache.get(messageId);
    if (!message) return;
    let title = message.content || '';
    title = title.split('@所有人').join(' ');
    roles.forEach(role => { title = title.split('@' + role.name).join(' '); });
    title = title.replace(/\s+/g, ' ').trim().slice(0, 42) || '来自团队频道的任务';
    const params = new URLSearchParams({title, description: message.content || ''});
    const first = Array.isArray(message.mentions) && message.mentions.length ? message.mentions[0] : null;
    if (first) {
      params.set('owner_key', first.key);
      if (first.key === 'doubao') params.set('template_key', 'content_draft');
      if (first.key === 'codex') params.set('template_key', 'douyin_single');
      if (first.key === 'claude_code' || first.key === 'opencode') params.set('template_key', 'tech_task');
    }
    window.location.href = '/tasks/new?' + params.toString();
  }

  input.addEventListener('compositionstart', () => { composing = true; });
  input.addEventListener('compositionend', () => { composing = false; });
  input.addEventListener('input', () => {
    autoResize();
    updateMentionStatus();
    updateMentionMenu();
  });
  input.addEventListener('click', updateMentionMenu);
  input.addEventListener('keydown', event => {
    if (event.isComposing || composing) return;
    if (!mentionMenu.hidden) {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        mentionIndex = (mentionIndex + 1) % mentionItems.length;
        renderMentionMenu();
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        mentionIndex = (mentionIndex - 1 + mentionItems.length) % mentionItems.length;
        renderMentionMenu();
      } else if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault();
        const role = mentionItems[mentionIndex];
        if (role) selectMention(role);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        closeMentionMenu();
      }
      return;
    }
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  });
  sendButton.addEventListener('click', sendMessage);

  window.mentionRole = mentionRole;
  window.mentionAll = mentionAll;
  window.useStarter = useStarter;

  async function pollUpdates() {
    if (document.hidden || polling) return;
    polling = true;
    try {
      const [messagesResponse, jobsResponse] = await Promise.all([
        fetch('/api/chat/messages?after_id=' + lastId),
        fetch('/api/chat/jobs?active_only=true')
      ]);
      if (messagesResponse.ok) {
        const items = await messagesResponse.json();
        items.forEach(item => appendMessage(item, item.sender !== '老板'));
      }
      if (jobsResponse.ok) {
        reconcilePending(await jobsResponse.json());
      }
    } catch (_) {
      /* 本地服务暂时不可用时静默重试 */
    } finally {
      polling = false;
    }
  }

  initMessages();
  autoResize();
  updateMentionStatus();
  setInterval(pollUpdates, 3000);
})();
