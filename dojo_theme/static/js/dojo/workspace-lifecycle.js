(function () {
  'use strict';
  const states = new Map();
  const terminal = new Set(['succeeded', 'failed']);
  const activePhases = new Set(['queued', 'stopping', 'creating', 'booting', 'connecting']);
  const labels = {queued:'请求已接收', stopping:'正在保存并停止', creating:'正在创建环境', booting:'客户机准备中', connecting:'正在连接画面', ready:'环境已就绪', stopped:'环境已停止', failed:'操作未完成'};
  let polling = false;
  let pollTimer = 0;
  let lastPollAt = 0;
  let lastBroadcastAt = 0;
  const sync = typeof BroadcastChannel === 'function' ? new BroadcastChannel('AISecEdu-Workspace-Lifecycle') : null;
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const key = () => crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2);
  const fullJitterBackoff = (attempt, baseMs = 500, capMs = 15000) => {
    const k = Math.max(1, Math.floor(attempt || 1));
    const upper = Math.min(capMs, baseMs * Math.pow(2, k - 1));
    return Math.floor(Math.random() * upper);
  };

  function getReconnectFrost(s) {
    return s?.frame?.closest('.challenge-workspace-surface')?.querySelector('[data-workspace-reconnect-frost]') || null;
  }

  function showReconnectFrost(s, snapshotDataUrl, detail) {
    const frost = getReconnectFrost(s);
    if (!frost) return;
    if (snapshotDataUrl) s.lastSnapshotDataUrl = snapshotDataUrl;
    const img = frost.querySelector('[data-workspace-reconnect-img]');
    if (img) {
      if (s.lastSnapshotDataUrl) {
        img.src = s.lastSnapshotDataUrl;
        img.hidden = false;
      } else {
        img.hidden = true;
      }
    }
    const detailNode = frost.querySelector('[data-workspace-reconnect-detail]');
    if (detailNode) {
      detailNode.textContent = detail || '你的实验进程与文件仍在后台安全运行';
    }
    frost.hidden = false;
  }

  function hideReconnectFrost(s) {
    const frost = getReconnectFrost(s);
    if (frost) frost.hidden = true;
  }

  async function api(url, method='GET', body=null, headers={}, signal=null) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 25000);
    const onAbort = () => controller.abort();
    if (signal) {
      if (signal.aborted) controller.abort();
      else signal.addEventListener('abort', onAbort, {once:true});
    }
    try {
      const transport = typeof CTFd !== 'undefined' && CTFd.fetch ? CTFd.fetch : window.fetch;
      const response = await transport(url, {method, credentials:'same-origin', cache:'no-store', signal:controller.signal, headers:{Accept:'application/json', 'Content-Type':'application/json', 'CSRF-Token':window.init?.csrfNonce || '', ...headers}, ...(body === null ? {} : {body:JSON.stringify(body)})});
      const result = await response.json();
      if (!response.ok || result.success === false) {
        const error = Error(typeof result.error === 'string' ? result.error : result.error?.message || '环境操作暂时不可用，请重试。');
        error.operationId = result.operationId;
        error.status = response.status;
        throw error;
      }
      return result;
    } finally {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', onAbort);
    }
  }

  async function waitOperation(operationId, options={}) {
    const signal = options.signal || null;
    const deadline = Date.now() + (options.timeoutMs || 300000);
    while (Date.now() < deadline) {
      if (signal?.aborted) {
        const abortError = new Error('操作已取消');
        abortError.name = 'AbortError';
        throw abortError;
      }
      const response = await api('/pwncollege_api/v1/docker/operations/' + operationId, 'GET', null, {}, signal);
      const job = response.operation;
      if (job && terminal.has(job.status)) {
        if (job.status === 'failed') {
          const error = Error(job.error || job.result?.error || '环境操作未完成，请重试。');
          error.operation = job;
          throw error;
        }
        return job.result || {success:true, operation:job};
      }
      await sleep(1000 + Math.random() * 500);
    }
    throw Error('环境操作等待超时，请重试。');
  }

  function clearPollTimer() {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = 0;
    }
  }

  function nextPollDelay() {
    if (!states.size || document.hidden) return null;
    let hasActive = false;
    let hasReady = false;
    let hasStopped = false;
    for (const [root, s] of states) {
      if (!root.isConnected) { states.delete(root); continue; }
      if (s.busy || s.jobId || s.connectionPending || activePhases.has(s.phase)) {
        hasActive = true;
        break;
      }
      if (s.phase === 'ready') {
        if (s.connected || (typeof isPopout === 'function' && isPopout($(s.root)))) hasReady = true;
        else hasActive = true;
      } else if (s.phase === 'failed') {
        if (s.retries < 6 && !(Date.now() < (s.errorUntil || 0))) hasActive = true;
        else hasReady = true;
      } else if (s.phase === 'stopped') {
        hasStopped = true;
      }
    }
    if (!states.size) return null;
    if (hasActive) return Math.round(1500 + Math.random() * 500);
    if (hasReady) return Math.round(30000 + Math.random() * 6000);
    if (hasStopped) return null;
    return Math.round(30000 + Math.random() * 6000);
  }

  function scheduleNextPoll(delayOverride=null) {
    clearPollTimer();
    const delay = delayOverride !== null ? delayOverride : nextPollDelay();
    if (delay === null || document.hidden) return;
    pollTimer = setTimeout(() => {
      pollTimer = 0;
      scan();
      poll();
    }, delay);
  }

  function isEmbedMode() {
    return document.documentElement?.dataset?.xjEmbed === 'true';
  }

  function isLoadingOverlayVisible(s) {
    const panel = s?.frame?.closest('.challenge-workspace-surface')?.querySelector('[data-workspace-loading]');
    return Boolean(panel && panel.classList.contains('is-active'));
  }

  function attach(root) {
    if (states.has(root)) return states.get(root);
    const workspace = root.closest('.challenge-workspace');
    if (!workspace) return null;
    const panel = document.createElement('section');
    panel.className = 'workspace-operation';
    panel.dataset.workspaceOperation = '';
    panel.setAttribute('role', 'status');
    panel.setAttribute('aria-live', 'polite');
    panel.hidden = true;
    panel.innerHTML = '<div class="workspace-operation-heading"><i class="fas fa-circle" aria-hidden="true"></i><strong data-operation-title>正在同步环境状态…</strong><span data-operation-elapsed></span><button type="button" data-operation-reconnect hidden>重新连接</button></div><p data-operation-detail></p>';
    const anchor = workspace.querySelector('.challenge-workspace-body');
    workspace.insertBefore(panel, anchor || root);
    const s = {root, panel, frame:workspace.querySelector('#workspace-iframe'), phase:'queued', busy:false, jobId:null, finished:new Set(), generation:0, lastConnect:0, lastWorkspaceId:null, retries:0, lastSnapshotDataUrl:''};
    states.set(root, s);
    panel.querySelector('button').addEventListener('click', () => { s.lastWorkspaceId = null; s.lastConnect = 0; s.retries = 0; poll({force:true}); });
    const frostBtn = getReconnectFrost(s)?.querySelector('[data-workspace-reconnect-now]');
    if (frostBtn && !frostBtn.dataset.boundReconnect) {
      frostBtn.dataset.boundReconnect = '1';
      frostBtn.addEventListener('click', () => { s.lastConnect = 0; s.retries = 0; poll({force:true}); });
    }
    return s;
  }

  function controls(s, busy) {
    s.busy = busy;
    const root = $(s.root);
    if (typeof setActionbarBusy === 'function') setActionbarBusy(root, busy);
    root.attr('aria-busy', String(busy));
    root.find('.challenge-restart,.challenge-stop,.challenge-reset').each(function () {
      const active = busy && this.classList.contains('challenge-' + s.action);
      const icon = this.querySelector('i');
      const text = this.querySelector('span');
      if (!this.dataset.lifecycleLabel) this.dataset.lifecycleLabel = text?.textContent || '';
      if (icon && !icon.dataset.lifecycleIcon) icon.dataset.lifecycleIcon = icon.className;
      if (icon) icon.className = active ? 'fas fa-spinner fa-spin' : icon.dataset.lifecycleIcon;
      if (text) text.textContent = active ? ({restart:'重启中…',stop:'停止中…',reset:'重置中…'})[s.action] : this.dataset.lifecycleLabel;
    });
  }

  function render(s, phase, detail) {
    s.phase = phase;
    s.panel.dataset.phase = phase;
    s.panel.querySelector('[data-operation-title]').textContent = labels[phase] || phase;
    s.panel.querySelector('[data-operation-detail]').textContent = detail || '';
    s.panel.querySelector('.workspace-operation-heading > i').className = activePhases.has(phase) ? 'fas fa-spinner fa-spin' : phase === 'failed' ? 'fas fa-exclamation-circle' : phase === 'ready' ? 'fas fa-check-circle' : 'fas fa-stop-circle';
    s.panel.querySelector('[data-operation-reconnect]').hidden = phase !== 'failed' || s.busy;
    const elapsed = s.started ? Math.floor((Date.now() - s.started) / 1000) : 0;
    s.panel.querySelector('[data-operation-elapsed]').textContent = elapsed && !['ready','stopped'].includes(phase) ? `已等待 ${elapsed} 秒` : '';
    const overlayVisible = isLoadingOverlayVisible(s);
    if (overlayVisible && phase === 'failed' && s.frame && typeof showWorkspaceLoadError === 'function') {
      showWorkspaceLoadError(s.frame, { error: detail || '画面连接失败，请点击重试。' }, s.frame.dataset.workspaceLoadId);
    }
    const shouldShowBanner = !isEmbedMode() && phase === 'failed' && !overlayVisible;
    s.panel.hidden = !shouldShowBanner;
  }

  function invalidate(s, options = {}) {
    const clearSrc = options.clearSrc !== false;
    s.generation++;
    s.connectionPending = false;
    s.connected = false;
    if (!s.frame) return;
    if (typeof cancelWorkspaceLoad === 'function') cancelWorkspaceLoad(s.frame, {silentTelemetry:true});
    if (clearSrc) {
      s.frame.removeAttribute('src');
      s.frame.dataset.workspaceId = '';
      hideReconnectFrost(s);
    } else {
      showReconnectFrost(s, options.snapshotDataUrl || '', '连接暂时中断，你的实验进程与文件仍在后台安全运行');
    }
    s.frame.dataset.workspaceReady = 'false';
    const remote = window.AISecEduRemoteConsole?.forElement(s.root);
    if (remote) { remote.connected = false; remote.ready = false; }
  }

  function selectedService(s) {
    const root = $(s.root);
    return (typeof requestedWorkspaceService === 'function' && requestedWorkspaceService(root)) || root.find('.workspace-service.active').attr('data-service') || s.service || (typeof getRecentService === 'function' && getRecentService(root)) || root.find('.workspace-service').first().attr('data-service') || 'desktop:6080';
  }

  function matches(s, data) {
    const expected = s.root.querySelector('.current-challenge-id');
    if (!expected || !data.challengeId) return true;
    const normalize = value => typeof normalizeWorkspaceDojo === 'function' ? normalizeWorkspaceDojo(value) : String(value);
    return data.challengeId === expected.dataset.challengeReferenceId && normalize(data.dojoId) === normalize(expected.dataset.dojoId);
  }

  function connected(s) {
    s.connectionPending = false;
    s.connected = true;
    s.retries = 0;
    s.disconnectedAt = null;
    s.started = null;
    controls(s, false);
    hideReconnectFrost(s);
    if (s.frame && typeof finishWorkspaceLoad === 'function') finishWorkspaceLoad(s.frame, s.frame.dataset.workspaceLoadId);
    render(s, 'ready', s.successMessage || '可以继续实验，停止或重启会保留已保存的文件。');
    scheduleNextPoll();
  }

  async function connect(s, data) {
    const minCooldown = s.retries > 0 ? fullJitterBackoff(s.retries) : 0;
    if (!s.frame || s.connectionPending || (minCooldown > 0 && Date.now() - s.lastConnect < minCooldown)) return;
    if (
      s.frame.getAttribute('aria-busy') === 'true' &&
      s.frame.dataset.workspaceId &&
      s.frame.dataset.workspaceId === data.workspaceId &&
      s.frame.getAttribute('src') &&
      s.frame.getAttribute('src') !== 'about:blank'
    ) {
      return;
    }
    const root = $(s.root);
    if (typeof isPopout === 'function' && isPopout(root)) {
      setActionbarRunning(root, true);
      prepareDedicatedWorkspace(root, selectedService(s));
      s.lastWorkspaceId = data.workspaceId;
      s.connected = true;
      render(s, 'ready', '实验入口已更新，可以打开当前环境。');
      return;
    }
    s.service = selectedService(s);
    s.lastConnect = Date.now();
    s.connectionPending = true;
    s.retries++;
    const generation = ++s.generation;
    const name = String(s.service).split(':')[0];
    const query = new URLSearchParams();
    if (['desktop','desktop-windows','code','terminal'].includes(name)) query.set('service', name);
    else query.set('port', String(s.service).split(':')[1] || '');
    if (name === 'ssh') { selectService(s.service, false); connected(s); return; }
    render(s, 'connecting', '正在获取当前环境的新连接地址，完成后自动显示画面。');
    const loadId = typeof beginWorkspaceLoad === 'function' ? beginWorkspaceLoad(s.frame, s.service) : String(generation);
    s.frame.dataset.workspaceLoadId = loadId;
    try {
      const descriptor = await api('/pwncollege_api/v1/workspace?' + query);
      if (s.generation !== generation || s.busy) return;
      if (!descriptor.active || !descriptor.iframe_src || descriptor.workspace_id !== data.workspaceId) throw Error('运行环境已变化，正在重新同步连接。');
      const url = new URL(descriptor.iframe_src, location.origin);
      if (descriptor.setPort) url.port = location.port;
      url.searchParams.set('xuanjia_generation', descriptor.workspace_id + '-' + generation);
      s.frame.dataset.workspaceId = descriptor.workspace_id;
      s.frame.dataset.workspaceRuntime = descriptor.runtime_environment || '';
      s.frame.dataset.workspaceViewOnly = String(Boolean(descriptor.view_only));
      s.frame.dataset.workspaceService = s.service;
      s.frame.hidden = false;
      s.lastWorkspaceId = descriptor.workspace_id;
      if (typeof updateWorkspaceSessionStatus === 'function') updateWorkspaceSessionStatus(s.frame, descriptor);
      if (typeof updateWorkspaceWebAddress === 'function') updateWorkspaceWebAddress(s.frame, s.service, url, descriptor.web_url);
      const remote = window.AISecEduRemoteConsole?.forElement(s.root);
      if (remote && typeof remote.setVncCredentials === 'function') {
        remote.setVncCredentials(descriptor.workspace_id, descriptor.vnc_password || '');
      }
      s.frame.addEventListener('load', () => {
        if (s.generation !== generation) return;
        if (!['desktop','desktop-windows'].includes(name)) connected(s);
      }, {once:true});
      s.frame.src = url.toString();
      setTimeout(() => {
        if (s.generation !== generation || !s.connectionPending) return;
        s.connectionPending = false;
        s.disconnectedAt = Date.now();
        render(s, 'failed', '画面尚未连接成功，系统会自动重试；也可以点击“重新连接”，无需刷新页面。');
        scheduleNextPoll();
      }, 30000);
    } catch (error) {
      if (s.generation !== generation) return;
      s.connectionPending = false;
      render(s, 'failed', error.message || '正在重新连接实验画面。');
      scheduleNextPoll();
    }
  }

  async function follow(s, job) {
    if (!job || s.finished.has(job.id)) return;
    s.jobId = job.id;
    s.action = job.action;
    s.started = job.startedAt * 1000;
    if (!terminal.has(job.status)) {
      controls(s, true);
      render(s, job.phase, job.message);
      return;
    }
    s.finished.add(job.id);
    s.jobId = null;
    controls(s, false);
    if (job.status === 'failed') {
      s.started = null;
      s.errorUntil = Infinity;
      render(s, 'failed', job.error || job.result?.error || '操作未完成，请重试。');
    } else if (job.action === 'stop') {
      s.started = null;
      s.lastWorkspaceId = null;
      setActionbarRunning($(s.root), false);
      showWorkspaceStopped($(s.root));
      render(s, 'stopped', '环境已停止，已保存的文件保留。点击“重启”可继续。');
      window.dispatchEvent(new CustomEvent('dojo:workspace-stopped'));
    } else {
      s.errorUntil = 0;
      s.expectReplacement = job.action === 'restart' || job.result?.runtimeRestarted;
      s.lastWorkspaceId = null;
      s.lastConnect = 0;
      s.retries = 0;
      s.successMessage = job.action === 'reset' ? '本题已恢复起始状态，其他题目文件与历史成绩保留。' : '';
      render(s, 'booting', '运行环境已创建，正在等待客户机和实验文件准备完成…');
    }
    window.dispatchEvent(new CustomEvent('dojo:attempt-changed'));
  }

  async function applyStatus(s, data) {
    if (data.operation && !s.finished.has(data.operation.id)) await follow(s, data.operation);
    if (s.jobId && data.operation?.id !== s.jobId) {
      try { await follow(s, (await api('/pwncollege_api/v1/docker/operations/' + s.jobId)).operation); }
      catch (error) { if (error.status === 404) { s.jobId = null; controls(s, false); render(s, 'failed', error.message); } }
    }
    if (s.busy || Date.now() < (s.errorUntil || 0)) return;
    if (!matches(s, data)) { setActionbarRunning($(s.root), false); render(s, 'stopped', '当前运行的是另一道题目；点击“重启”可启动本题。'); return; }
    if (s.expectReplacement && data.workspaceId === s.previousWorkspaceId) return;
    if (data.workspaceId && data.workspaceId !== s.previousWorkspaceId) s.expectReplacement = false;
    if (data.phase === 'stopped') {
      if (s.lastWorkspaceId || s.phase !== 'stopped') { invalidate(s); setActionbarRunning($(s.root), false); showWorkspaceStopped($(s.root)); }
      s.lastWorkspaceId = null;
      render(s, 'stopped', data.message);
      return;
    }
    setActionbarRunning($(s.root), true);
    if (data.phase !== 'ready') { render(s, data.phase, data.message); return; }
    const frameId = s.frame?.dataset.workspaceId;
    const missing = !s.frame?.getAttribute('src') || s.frame.getAttribute('src') === 'about:blank';
    if (s.connectionPending) return;
    if (s.lastWorkspaceId !== data.workspaceId || frameId !== data.workspaceId || missing || s.disconnectedAt || !s.connected) {
      if (s.retries < 6) await connect(s, data);
      else render(s, 'failed', '环境已启动，但画面连接尚未恢复。请点击“重新连接”重试。');
    } else if (s.phase !== 'ready') render(s, 'ready', s.successMessage || '环境已就绪。');
  }

  async function applySnapshot(data) {
    for (const [root, s] of states) {
      if (!root.isConnected) { states.delete(root); continue; }
      await applyStatus(s, data);
    }
    window.dispatchEvent(new CustomEvent('aisecedu:workspace-status', {detail: data}));
  }

  async function poll(options={}) {
    const force = Boolean(options && options.force);
    if (polling || document.hidden || !states.size) return;
    if (!force && lastBroadcastAt) {
      const target = nextPollDelay();
      if (target !== null && (Date.now() - lastBroadcastAt) < target * 0.8) {
        scheduleNextPoll(Math.max(500, target - (Date.now() - lastBroadcastAt)));
        return;
      }
    }
    polling = true;
    clearPollTimer();
    try {
      const payload = await api('/pwncollege_api/v1/workspace/status');
      const data = payload.data || payload;
      lastPollAt = Date.now();
      sync?.postMessage({type:'status', at:lastPollAt, data});
      await applySnapshot(data);
    } catch (error) {
      for (const s of states.values()) if (s.busy || s.connectionPending) render(s, s.phase, '正在等待平台响应，连接恢复后会自动同步；请勿重复提交操作。');
    } finally {
      polling = false;
      scheduleNextPoll();
    }
  }

  async function submit(s, action, body) {
    s.action = action;
    s.started = Date.now();
    s.previousWorkspaceId = s.frame?.dataset.workspaceId || s.lastWorkspaceId;
    s.errorUntil = 0;
    s.service = selectedService(s);
    controls(s, true);
    invalidate(s);
    render(s, 'queued', ({stop:'停止请求正在提交，已保存的文件会保留。',restart:'重启请求正在提交，正在准备新的连接。',reset:'正在恢复本题的起始状态…'})[action]);
    const requestId = key();
    try {
      let result;
      for (let attempt = 0; attempt < 2; attempt++) {
        try { result = await api('/pwncollege_api/v1/docker' + (action === 'reset' ? '/reset' : ''), action === 'stop' ? 'DELETE' : 'POST', body, {Prefer:'respond-async', 'Idempotency-Key':requestId}); break; }
        catch (error) {
          if (error.operationId) { result = {operationId:error.operationId}; break; }
          if (error.status || attempt) throw error;
          await sleep(1000);
        }
      }
      if (!result?.operationId) throw Error('服务器未返回操作编号，请重新同步环境状态。');
      s.jobId = result.operationId;
      sync?.postMessage({operationId:s.jobId});
      await follow(s, (await api('/pwncollege_api/v1/docker/operations/' + s.jobId)).operation);
      poll({force:true});
    } catch (error) {
      controls(s, false);
      s.errorUntil = Infinity;
      render(s, 'failed', error.message || '提交失败，请重试。');
      scheduleNextPoll();
    }
  }

  async function act(event, action, privileged, confirmed=false) {
    event.preventDefault();
    const root = event.target.closest('.workspace-controls');
    const s = root && attach(root);
    if (!s || s.busy) return;
    if (action === 'reset') {
      controls(s, true);
      render(s, 'queued', '正在核对本题的重置范围…');
      try {
        const preview = await api('/pwncollege_api/v1/docker/reset');
        const expected = root.querySelector('.current-challenge-id');
        if (String(preview.challengeId) !== expected.value) throw Error('当前题目已变化，请先启动本题再重置。');
        const scope = preview.scope === 'question-code' ? '仅恢复本题代码文件，并自动保存恢复点。' : preview.scope === 'question-state' ? '重新开始本题情境状态。' : '将本题 Windows 磁盘恢复为干净的起始环境；本题当前改动保存在恢复点中。';
        const message = scope + '\n其他题目文件、个人 Home 目录和历史成绩保留。' + (preview.files?.length ? '\n恢复文件：\n' + preview.files.join('\n') : '');
        const ok = await confirmWorkspaceAction(message, {title:'重置当前题目', confirmLabel:'恢复本题起始状态', confirmStyle:'danger', kind:'danger'});
        controls(s, false);
        if (!ok) { poll({force:true}); return; }
        return submit(s, action, {challengeId:preview.challengeId, dojoId:preview.dojoId, containerId:preview.containerId, scope:preview.scope});
      } catch (error) { controls(s, false); s.errorUntil = Infinity; render(s, 'failed', error.message); return; }
    }
    if (!confirmed) {
      const ok = await confirmWorkspaceAction('正在运行的进程会结束；已保存的文件与客户机磁盘会保留。', {title:action === 'stop' ? '停止当前环境' : '重启当前环境', confirmLabel:action === 'stop' ? '停止环境' : '重启并保留文件'});
      if (!ok) return;
    }
    if (action === 'stop') return submit(s, action, {});
    const params = await challengeLaunchParameters($(root), privileged === undefined ? $(root).find('.workspace-change-privilege').attr('data-privileged') === 'true' : privileged);
    return submit(s, action, params);
  }

  document.addEventListener('click', event => {
    const button = event.target.closest('.challenge-restart,.challenge-stop,.challenge-reset');
    if (!button || !button.closest('.workspace-controls') || button.disabled) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    act({target:button,preventDefault(){}}, button.classList.contains('challenge-stop') ? 'stop' : button.classList.contains('challenge-reset') ? 'reset' : 'restart').catch(error => {
      const s = attach(button.closest('.workspace-controls')); controls(s, false); render(s, 'failed', error.message);
    });
  }, true);

  window.addEventListener('message', event => {
    const ch = event.data?.channel;
    if (ch !== 'xuanjia:console-v1' && ch !== 'xuanjia:console-v2') return;
    if (event.data?.type === 'runtime-escape' && window.parent && window.parent !== window) {
      try { window.parent.postMessage({ type: 'xj:runtime-escape', channel: 'xuanjia:console-v2' }, window.location.origin); } catch (_err) {}
      return;
    }
    if (!['ready', 'connection', 'connection-state'].includes(event.data.type)) return;
    for (const s of states.values()) {
      if (!s.frame?.src || event.source !== s.frame.contentWindow || event.origin !== new URL(s.frame.src, location.href).origin) continue;
      const remote = window.AISecEduRemoteConsole?.forElement(s.root);
      if (remote?.nonce && event.data.nonce !== remote.nonce) continue;
      if (s.busy || !s.frame.dataset.workspaceId) continue;
      if (event.data.snapshotDataUrl) s.lastSnapshotDataUrl = event.data.snapshotDataUrl;
      if (event.data.connected) connected(s);
      else if (s.phase === 'ready' && !s.busy) {
        s.disconnectedAt = Date.now();
        s.connected = false;
        showReconnectFrost(s, event.data.snapshotDataUrl || '', '连接暂时中断，你的实验进程与文件仍在后台安全运行');
        render(s, 'connecting', '连接暂时中断，正在自动重新连接…');
        const backoff = fullJitterBackoff(s.retries + 1);
        scheduleNextPoll(Math.max(150, backoff));
      }
    }
  });
  sync?.addEventListener('message', async event => {
    if (event.data?.type === 'status' && event.data.data) {
      lastBroadcastAt = Number(event.data.at) || Date.now();
      lastPollAt = Math.max(lastPollAt, lastBroadcastAt);
      scan();
      if (states.size) await applySnapshot(event.data.data);
      scheduleNextPoll();
      return;
    }
    if (!/^[a-f0-9]{32}$/.test(event.data?.operationId || '')) return;
    try { const job = (await api('/pwncollege_api/v1/docker/operations/' + event.data.operationId)).operation; for (const s of states.values()) { if (job.status === 'running') invalidate(s); await follow(s, job); } poll({force:true}); } catch (_) {}
  });
  const originalStart = window.actionStartChallenge;
  if (originalStart) window.actionStartChallenge = (event, privileged) => event.target.closest?.('.workspace-controls') ? act(event, 'restart', privileged, true) : originalStart(event, privileged);
  function scan() { document.querySelectorAll('.workspace-controls').forEach(attach); }
  function onForeground() {
    if (document.hidden) {
      clearPollTimer();
      return;
    }
    scan();
    if (!states.size) return;
    const allStopped = Array.from(states.values()).every(s => s.phase === 'stopped' && !s.busy && !s.jobId);
    const minInterval = allStopped ? 15000 : 10000;
    if (Date.now() - lastPollAt > minInterval || Array.from(states.values()).some(s => s.busy || s.jobId || activePhases.has(s.phase))) {
      poll({force:true});
    } else {
      scheduleNextPoll();
    }
  }
  function start() { scan(); poll({force:true}); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, {once:true}); else start();
  window.addEventListener('focus', onForeground);
  window.addEventListener('online', () => {
    if (document.hidden || !states.size) return;
    window.setTimeout(() => poll({force:true}), 50);
  });
  document.addEventListener('visibilitychange', onForeground);
  window.addEventListener('dojo:attempt-changed', () => { scan(); if (states.size) poll({force:true}); });
  window.AISecEduWorkspaceLifecycle = {
    poll: (opts) => poll({force:true, ...(opts || {})}),
    waitOperation,
    reconnect(element) {const s=states.get(element.closest('.challenge-workspace')?.querySelector('.workspace-controls'));if(s){invalidate(s, {clearSrc:false});s.errorUntil=0;s.lastConnect=0;s.retries=0;poll({force:true});}}
  };
})();
