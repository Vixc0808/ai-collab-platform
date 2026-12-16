function showToast(message, isError = false) {
  const toast = document.getElementById('toast');
  if (!toast) return;
  toast.textContent = message;
  toast.classList.toggle('toast-error', Boolean(isError));
  toast.classList.add('toast-show');
  window.clearTimeout(window.__toastTimer);
  window.__toastTimer = window.setTimeout(() => toast.classList.remove('toast-show'), 3200);
}

async function postJson(url, payload) {
  try {
    const response = await fetch(url, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload || {})
    });
    let data = {};
    try { data = await response.json(); } catch (_) { data = {}; }
    return {ok: response.ok, status: response.status, data};
  } catch (error) {
    return {ok: false, status: 0, data: {detail: '连接本地服务失败：' + error.message}};
  }
}

async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    return navigator.clipboard.writeText(text);
  }
  const area = document.createElement('textarea');
  area.value = text;
  area.style.position = 'fixed';
  area.style.opacity = '0';
  document.body.appendChild(area);
  area.select();
  document.execCommand('copy');
  document.body.removeChild(area);
}

function openAppConfirm(options = {}) {
  return new Promise(resolve => {
    const modal = document.getElementById('appModal');
    const titleEl = document.getElementById('appModalTitle');
    const messageEl = document.getElementById('appModalMessage');
    const inputWrap = document.getElementById('appModalInputWrap');
    const labelEl = document.getElementById('appModalLabel');
    const inputEl = document.getElementById('appModalInput');
    const hintEl = document.getElementById('appModalHint');
    const cancelBtn = document.getElementById('appModalCancel');
    const confirmBtn = document.getElementById('appModalConfirm');
    if (!modal) { resolve(null); return; }

    const hasInput = Object.prototype.hasOwnProperty.call(options, 'inputLabel');
    titleEl.textContent = options.title || '请确认';
    messageEl.textContent = options.message || '';
    inputWrap.hidden = !hasInput;
    labelEl.textContent = options.inputLabel || '';
    inputEl.value = options.initialValue || '';
    inputEl.placeholder = options.placeholder || '';
    hintEl.textContent = options.hint || '';
    hintEl.hidden = !options.hint;
    cancelBtn.textContent = options.cancelText || '取消';
    confirmBtn.textContent = options.confirmText || '确认';
    confirmBtn.classList.toggle('btn-danger', Boolean(options.danger));
    confirmBtn.classList.toggle('btn-primary', !options.danger);

    const updateConfirm = () => {
      if (options.expectedInput !== undefined) {
        confirmBtn.disabled = inputEl.value.trim() !== options.expectedInput;
      } else {
        confirmBtn.disabled = false;
      }
    };

    const previousFocus = document.activeElement;
    const cleanup = () => {
      modal.hidden = true;
      modal.classList.remove('modal-show');
      confirmBtn.onclick = null;
      cancelBtn.onclick = null;
      modal.onclick = null;
      inputEl.oninput = null;
      document.removeEventListener('keydown', onKeydown);
      if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
    };
    const finish = value => {
      cleanup();
      resolve(value);
    };
    const onKeydown = event => {
      if (event.key === 'Escape') { event.preventDefault(); finish(null); }
      if (event.key === 'Enter' && hasInput && !confirmBtn.disabled) { event.preventDefault(); finish(inputEl.value); }
    };

    confirmBtn.onclick = () => {
      if (!confirmBtn.disabled) finish(hasInput ? inputEl.value : true);
    };
    cancelBtn.onclick = () => finish(null);
    modal.onclick = event => { if (event.target === modal) finish(null); };
    inputEl.oninput = updateConfirm;
    document.addEventListener('keydown', onKeydown);
    modal.hidden = false;
    requestAnimationFrame(() => modal.classList.add('modal-show'));
    updateConfirm();
    if (hasInput) {
      inputEl.focus();
      inputEl.select();
    } else {
      cancelBtn.focus();
    }
  });
}
window.openAppConfirm = openAppConfirm;
