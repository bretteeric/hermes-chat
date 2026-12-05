/* hermes-chat 前端：對話清單、Markdown 渲染、SSE 逐字串流、工具進度、停止 */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const el = {
    app: document.querySelector('.app'),
    sidebar: $('sidebar'),
    convList: $('conv-list'),
    newChat: $('new-chat'),
    title: $('chat-title'),
    messages: $('messages'),
    empty: $('empty-state'),
    composer: $('composer'),
    input: $('input'),
    send: $('send'),
    stop: $('stop'),
    toggle: $('toggle-sidebar'),
    status: $('status'),
  };

  const state = {
    conversations: [],
    currentId: null,
    streaming: false,
    controller: null,
  };

  // ------------------------------------------------------------------
  // 工具函式
  // ------------------------------------------------------------------
  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[ch]));
  }

  function renderMarkdown(text) {
    const src = text || '';
    if (!window.marked) return escapeHtml(src).replace(/\n/g, '<br>');
    window.marked.setOptions({ gfm: true, breaks: true });
    const html = window.marked.parse(src);
    return window.DOMPurify
      ? window.DOMPurify.sanitize(html, { USE_PROFILES: { html: true } })
      : html;
  }

  function toast(message) {
    let node = document.querySelector('.toast');
    if (!node) {
      node = document.createElement('div');
      node.className = 'toast';
      document.body.appendChild(node);
    }
    node.textContent = message;
    node.classList.add('show');
    clearTimeout(node._timer);
    node._timer = setTimeout(() => node.classList.remove('show'), 3200);
  }

  async function api(path, { method = 'GET', body } = {}) {
    const init = {
      method,
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    };
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    const res = await fetch(path, init);
    if (res.status === 401) {
      window.location.href = '/login';
      throw new Error('請重新登入');
    }
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      throw new Error((data && data.message) || `請求失敗（HTTP ${res.status}）`);
    }
    return data;
  }

  function nearBottom() {
    const box = el.messages;
    return box.scrollHeight - box.scrollTop - box.clientHeight < 140;
  }

  function scrollToBottom(force) {
    if (force || nearBottom()) {
      el.messages.scrollTop = el.messages.scrollHeight;
    }
  }

  // ------------------------------------------------------------------
  // 對話清單
  // ------------------------------------------------------------------
  async function refreshConversations() {
    try {
      const data = await api('/api/conversations');
      state.conversations = data.conversations || [];
      renderConversations();
    } catch (err) {
      toast(err.message);
    }
  }

  function renderConversations() {
    el.convList.innerHTML = '';
    if (!state.conversations.length) {
      const p = document.createElement('p');
      p.className = 'conv-empty';
      p.textContent = '還沒有對話';
      el.convList.appendChild(p);
      return;
    }
    for (const conv of state.conversations) {
      const item = document.createElement('div');
      item.className = 'conv-item' + (conv.id === state.currentId ? ' active' : '');

      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'conv-open';
      open.textContent = conv.title || '新對話';
      open.title = conv.title || '新對話';
      open.addEventListener('click', () => openConversation(conv.id));

      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'conv-del';
      del.textContent = '✕';
      del.title = '刪除對話';
      del.setAttribute('aria-label', '刪除對話');
      del.addEventListener('click', (event) => {
        event.stopPropagation();
        deleteConversation(conv.id, conv.title || '新對話');
      });

      item.append(open, del);
      el.convList.appendChild(item);
    }
  }

  async function newConversation() {
    if (state.streaming) return;
    try {
      const conv = await api('/api/conversations', { method: 'POST', body: {} });
      state.conversations.unshift(conv);
      state.currentId = conv.id;
      renderConversations();
      clearMessages();
      el.title.textContent = conv.title || '新對話';
      el.input.focus();
      closeSidebar();
    } catch (err) {
      toast(err.message);
    }
  }

  async function deleteConversation(id, title) {
    if (state.streaming) return;
    if (!window.confirm(`刪除對話「${title}」？此動作無法復原。`)) return;
    try {
      await api(`/api/conversations/${id}`, { method: 'DELETE' });
      state.conversations = state.conversations.filter((c) => c.id !== id);
      if (state.currentId === id) {
        state.currentId = null;
        clearMessages();
        el.title.textContent = '新對話';
        if (state.conversations.length) {
          await openConversation(state.conversations[0].id);
        }
      }
      renderConversations();
    } catch (err) {
      toast(err.message);
    }
  }

  async function openConversation(id) {
    if (state.streaming || id === state.currentId) {
      closeSidebar();
      return;
    }
    state.currentId = id;
    renderConversations();
    clearMessages();
    closeSidebar();
    try {
      const data = await api(`/api/conversations/${id}`);
      el.title.textContent = data.conversation.title || '新對話';
      for (const message of data.messages || []) {
        appendMessage(message.role, message.content);
      }
      scrollToBottom(true);
    } catch (err) {
      toast(err.message);
    }
  }

  function clearMessages() {
    el.messages.querySelectorAll('.msg').forEach((node) => node.remove());
    el.empty.classList.remove('hidden');
  }

  // ------------------------------------------------------------------
  // 訊息渲染
  // ------------------------------------------------------------------
  function appendMessage(role, text) {
    el.empty.classList.add('hidden');

    const wrap = document.createElement('div');
    wrap.className = `msg ${role === 'user' ? 'user' : 'assistant'}`;

    const avatar = document.createElement('div');
    avatar.className = 'avatar';
    avatar.textContent = role === 'user' ? '你' : '艾';
    avatar.setAttribute('aria-hidden', 'true');

    const body = document.createElement('div');
    body.className = 'msg-body';

    const who = document.createElement('div');
    who.className = 'msg-who';
    who.textContent = role === 'user' ? '你' : 'Hermes';

    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    if (role === 'user') {
      bubble.textContent = text;
    } else {
      bubble.classList.add('markdown');
      bubble.innerHTML = renderMarkdown(text || '');
    }

    body.append(who, bubble);
    wrap.append(avatar, body);
    el.messages.appendChild(wrap);
    return wrap;
  }

  function createToolChip(wrap) {
    const chip = document.createElement('div');
    chip.className = 'msg-tool hidden';
    chip.innerHTML = '<span class="dot"></span><span class="label">正在執行工具…</span>';
    wrap.querySelector('.msg-body').insertBefore(chip, wrap.querySelector('.bubble'));
    return chip;
  }

  function showToolChip(chip, label) {
    chip.classList.remove('hidden', 'static');
    chip.querySelector('.label').textContent = label || '正在執行工具…';
    scrollToBottom();
  }

  function hideToolChip(chip) {
    if (!chip) return;
    chip.classList.add('hidden');
  }

  function appendError(bubble, message) {
    const node = document.createElement('span');
    node.className = 'err';
    node.textContent = message || '發生錯誤';
    bubble.appendChild(node);
    scrollToBottom(true);
  }

  function appendNote(bubble, message) {
    const node = document.createElement('span');
    node.className = 'note';
    node.textContent = message;
    bubble.appendChild(node);
  }

  // ------------------------------------------------------------------
  // 送出 / 串流
  // ------------------------------------------------------------------
  function setBusy(busy) {
    state.streaming = busy;
    el.send.disabled = busy;
    el.stop.classList.toggle('hidden', !busy);
    el.status.classList.toggle('busy', busy);
    el.status.title = busy ? 'Hermes 正在回覆' : '就緒';
    el.input.disabled = busy;
    if (!busy) el.input.focus();
  }

  function autoGrow() {
    el.input.style.height = 'auto';
    el.input.style.height = `${Math.min(el.input.scrollHeight, 180)}px`;
  }

  async function ensureConversation() {
    if (state.currentId) return state.currentId;
    const conv = await api('/api/conversations', { method: 'POST', body: {} });
    state.conversations.unshift(conv);
    state.currentId = conv.id;
    renderConversations();
    el.title.textContent = conv.title || '新對話';
    return conv.id;
  }

  async function submitMessage() {
    if (state.streaming) return;
    const text = el.input.value.trim();
    if (!text) return;

    let conversationId;
    try {
      conversationId = await ensureConversation();
    } catch (err) {
      toast(err.message);
      return;
    }

    el.input.value = '';
    autoGrow();
    appendMessage('user', text);
    scrollToBottom(true);

    const assistant = appendMessage('assistant', '');
    const bubble = assistant.querySelector('.bubble');
    bubble.classList.add('pending');
    const chip = createToolChip(assistant);

    let received = '';
    let failed = false;
    let lastPaint = 0;
    let queued = false;

    const paint = (force = false) => {
      const now = performance.now();
      if (!force && now - lastPaint < 60) {
        if (!queued) {
          queued = true;
          setTimeout(() => { queued = false; paint(true); }, 70);
        }
        return;
      }
      lastPaint = now;
      if (received) bubble.classList.remove('pending');
      bubble.innerHTML = renderMarkdown(received);
      if (nearBottom()) scrollToBottom();
    };

    state.controller = new AbortController();
    setBusy(true);

    try {
      const res = await fetch(`/api/conversations/${conversationId}/messages`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify({ content: text }),
        signal: state.controller.signal,
      });

      if (res.status === 401) {
        window.location.href = '/login';
        return;
      }
      if (!res.ok || !res.body) {
        const data = await res.json().catch(() => null);
        throw new Error((data && data.message) || `伺服器回應 HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let newline;
        while ((newline = buffer.indexOf('\n')) >= 0) {
          const line = buffer.slice(0, newline).replace(/\r$/, '');
          buffer = buffer.slice(newline + 1);
          if (!line.startsWith('data:')) continue;
          const payload = line.slice(5).trim();
          if (!payload) continue;

          let event;
          try { event = JSON.parse(payload); } catch (_) { continue; }

          if (event.type === 'delta') {
            received += event.text || '';
            paint();
          } else if (event.type === 'tool') {
            showToolChip(chip, event.label);
          } else if (event.type === 'error') {
            failed = true;
            hideToolChip(chip);
            appendError(bubble, event.message);
          } else if (event.type === 'done') {
            hideToolChip(chip);
          }
        }
      }

      buffer += decoder.decode();
      paint(true);
      if (!failed && !received.trim()) {
        appendError(bubble, 'Hermes 沒有回傳內容，請再試一次。');
      }
    } catch (err) {
      if (err.name === 'AbortError') {
        appendNote(bubble, '（已停止；已收到的內容會保留在伺服器端）');
      } else {
        appendError(bubble, err.message || '連線中斷，請重新整理後再試。');
      }
    } finally {
      hideToolChip(chip);
      setBusy(false);
      state.controller = null;
      refreshConversations();
    }
  }

  // ------------------------------------------------------------------
  // 側邊欄（行動版）
  // ------------------------------------------------------------------
  function openSidebar() { el.app.classList.add('sidebar-open'); }
  function closeSidebar() { el.app.classList.remove('sidebar-open'); }

  // ------------------------------------------------------------------
  // 事件綁定
  // ------------------------------------------------------------------
  function bindEvents() {
    el.composer.addEventListener('submit', (event) => {
      event.preventDefault();
      submitMessage();
    });

    el.input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        submitMessage();
      }
    });

    el.input.addEventListener('input', autoGrow);

    el.stop.addEventListener('click', () => {
      if (state.controller) state.controller.abort();
    });

    el.newChat.addEventListener('click', newConversation);
    el.toggle.addEventListener('click', openSidebar);
    el.app.addEventListener('click', (event) => {
      if (el.app.classList.contains('sidebar-open')
          && !el.sidebar.contains(event.target)
          && event.target !== el.toggle) {
        closeSidebar();
      }
    });

    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') closeSidebar();
    });
  }

  async function init() {
    bindEvents();
    await refreshConversations();
    if (state.conversations.length) {
      await openConversation(state.conversations[0].id);
    }
    el.input.focus();
  }

  init();
})();
