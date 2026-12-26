/* Kārya Executive — Clean Frontend Controller */
(() => {
  'use strict';

  const state = {
    view: 'dispatch',
    taskMode: 'list',
    taskStatus: 'open',
    tasks: [],
    runs: [],
    metrics: {},
    activeArtifact: { title: 'Deliverable Preview', content: '', originalContent: '' },
    timerSec: 1500,
    elapsedSec: 0,
    timerId: null,
    mediaRecorder: null,
  };

  const $ = (id) => document.getElementById(id);
  const esc = (s) =>
    String(s ?? '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  function toast(msg, kind = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = msg;
    $('toastStack').appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    const isJson = (res.headers.get('content-type') || '').includes('application/json');
    const data = isJson ? await res.json() : await res.text();
    if (!res.ok) throw new Error((data && (data.error || data.detail)) || `HTTP ${res.status}`);
    return data;
  }

  function setBusy(btn, busy) {
    if (!btn) return;
    btn.classList.toggle('loading', busy);
    btn.disabled = busy;
  }

  function initTheme() {
    const saved = localStorage.getItem('karya_exec_theme') || 'light';
    document.documentElement.setAttribute('data-theme', saved);
    $('themeToggleBtn').textContent = saved === 'dark' ? '☀' : '☾';
    $('themeToggleBtn').addEventListener('click', () => {
      const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      localStorage.setItem('karya_exec_theme', next);
      $('themeToggleBtn').textContent = next === 'dark' ? '☀' : '☾';
    });
  }

  function switchView(view) {
    state.view = view;
    document.querySelectorAll('.nav-item').forEach((n) => n.classList.toggle('active', n.dataset.view === view));
    document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === `view-${view}`));
    if (view === 'tasks') renderTasks();
    if (view === 'artifacts') renderArtifacts();
    if (view === 'analytics') loadAnalytics();
  }

  async function checkHealth() {
    try {
      const h = await api('/api/health');
      $('healthDot').className = `dot ${h.key_configured ? 'ok' : 'warn'}`;
      $('healthText').textContent = h.key_configured ? 'Sarvam Ready' : 'Key Missing';
    } catch {
      $('healthDot').className = 'dot warn';
      $('healthText').textContent = 'Offline';
    }
  }

  async function refresh() {
    const ov = await api('/api/overview');
    state.tasks = ov.tasks || [];
    state.runs = ov.runs || [];
    state.metrics = ov.metrics || {};

    $('navOpenCount').textContent = state.metrics.open_tasks || 0;
    $('navArtCount').textContent = state.metrics.artifacts_count || 0;
    $('kpiDoNow').textContent = state.metrics.do_now || 0;
    $('kpiStreak').textContent = `${state.metrics.streak_days || 0}d`;

    const fm = state.metrics.today_focus_min || 0;
    const gm = state.metrics.daily_goal_min || 120;
    $('sideFocusVal').textContent = `${fm} / ${gm}m`;
    $('sideFocusBar').style.width = `${Math.min(100, Math.round((fm / Math.max(1, gm)) * 100))}%`;

    const sel = $('focusTaskSelect');
    const prev = sel.value;
    sel.innerHTML = `<option value="">General Deep Work</option>` +
      state.tasks.filter((t) => t.status === 'open').map((t) => `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join('');
    if (prev) sel.value = prev;

    if (state.view === 'tasks') renderTasks();
    if (state.view === 'artifacts') renderArtifacts();
  }

  // ── Dispatch / Agent Execution ──────────────────────────────────────────────
  async function runAgent(e) {
    e.preventDefault();
    const goal = $('goalInput').value.trim();
    if (goal.length < 3) return;
    const btn = $('runAgentBtn');
    setBusy(btn, true);
    $('traceMeta').textContent = 'Running…';
    try {
      const res = await api('/api/agent-run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          goal,
          preferred_tool: $('toolSelect').value,
          save_task: $('saveTaskCheck').checked,
        }),
      });
      $('traceMeta').textContent = `${res.latency_ms}ms · ${res.tool_used}`;
      $('traceList').innerHTML = (res.trace || [])
        .map((s) => `<div class="trace-step"><span class="trace-badge">${esc(s.step)}</span><div>${esc(s.detail)}</div></div>`)
        .join('');
      state.activeArtifact = {
        title: res.artifact_title,
        content: res.artifact_content,
        originalContent: res.artifact_content,
      };
      $('translateLangSelect').value = '';
      $('deliverableAudio').classList.add('hidden');
      $('artifactTitle').textContent = res.artifact_title;
      $('artifactBody').textContent = res.artifact_content;
      $('goalInput').value = '';
      await refresh();
      toast('Deliverable generated and saved.', 'success');
    } catch (err) {
      $('traceMeta').textContent = 'Error';
      toast(err.message, 'error');
    } finally {
      setBusy(btn, false);
    }
  }

  async function toggleDictate() {
    const btn = $('dictateBtn');
    if (state.mediaRecorder && state.mediaRecorder.state === 'recording') {
      state.mediaRecorder.stop();
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      toast('Microphone unavailable in this browser.', 'error');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      const chunks = [];
      state.mediaRecorder = mr;
      btn.classList.add('recording');
      $('dictateLabel').textContent = 'Stop';
      mr.ondataavailable = (ev) => ev.data.size && chunks.push(ev.data);
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        btn.classList.remove('recording');
        $('dictateLabel').textContent = 'Transcribing…';
        try {
          const fd = new FormData();
          fd.append('file', new Blob(chunks, { type: mr.mimeType || 'audio/webm' }), 'dictate.webm');
          fd.append('language_code', $('dictateLangSelect')?.value || 'auto');
          fd.append('mode', 'codemix');
          const res = await api('/api/dictate', { method: 'POST', body: fd });
          if (res.transcript) {
            $('goalInput').value = ($('goalInput').value + ' ' + res.transcript).trim();
            const corr = res.corrections ? ` · ${res.corrections} cleaned` : '';
            toast(`Transcribed via ${res.model}${corr}.`, 'success');
          }
        } catch (err) {
          toast(err.message, 'error');
        } finally {
          $('dictateLabel').textContent = 'Dictate';
          state.mediaRecorder = null;
        }
      };
      mr.start();
    } catch {
      toast('Microphone permission denied.', 'error');
    }
  }

  // ── Tasks & Eisenhower Matrix ───────────────────────────────────────────────
  const QUAD_META = {
    do_now: 'Do Now',
    schedule: 'Schedule',
    delegate: 'Delegate',
    drop: 'Defer / Drop',
  };

  function renderTasks() {
    const filtered = state.tasks.filter((t) => state.taskStatus === 'all' || t.status === state.taskStatus);
    $('taskSummaryText').textContent = `${filtered.length} task${filtered.length === 1 ? '' : 's'}`;

    const listView = $('tasksListView');
    const matrixView = $('tasksMatrixView');
    listView.classList.toggle('hidden', state.taskMode !== 'list');
    matrixView.classList.toggle('hidden', state.taskMode !== 'matrix');

    if (state.taskMode === 'list') {
      listView.innerHTML = filtered.length
        ? filtered.map((t) => `
          <div class="task-row ${t.status === 'done' ? 'done' : ''}">
            <div class="task-top">
              <input type="checkbox" class="task-check" data-tid="${esc(t.id)}" ${t.status === 'done' ? 'checked' : ''} />
              <span class="task-title">${esc(t.title)}</span>
              <span class="badge ${esc(t.quadrant)}">${QUAD_META[t.quadrant] || t.quadrant}</span>
              <span class="mono small muted">${t.estimate_min}m</span>
              <span class="mono small muted">${Math.round((t.priority_prob || 0) * 100)}%</span>
              ${t.status === 'open' ? `<button type="button" class="btn btn-ghost btn-sm" data-unstick-task="${esc(t.id)}" title="Get 90s starter step">Unstick</button><button type="button" class="btn btn-ghost btn-sm" data-triage-task="${esc(t.id)}" title="Re-triage with Sarvam Prism">Triage</button>` : ''}
              <button type="button" class="btn btn-ghost btn-sm" data-del-task="${esc(t.id)}">Delete</button>
            </div>
            ${t.notes ? `<p class="task-notes">${esc(t.notes)}</p>` : ''}
            ${(t.subtasks || []).length ? `<div class="subtask-row">${t.subtasks.map((s) => `<label class="subtask-item"><input type="checkbox" data-sid="${esc(s.id)}" ${s.done ? 'checked' : ''}/><span>${esc(s.label)}</span></label>`).join('')}</div>` : ''}
          </div>`).join('')
        : `<div class="card" style="padding:28px;text-align:center;" class="muted">No tasks in this filter.</div>`;

      listView.querySelectorAll('.task-check').forEach((cb) =>
        cb.addEventListener('change', async () => {
          await api(`/api/tasks/${encodeURIComponent(cb.dataset.tid)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: cb.checked ? 'done' : 'open' }),
          });
          await refresh();
        })
      );
      listView.querySelectorAll('[data-sid]').forEach((cb) =>
        cb.addEventListener('change', async () => {
          await api(`/api/subtasks/${encodeURIComponent(cb.dataset.sid)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ done: cb.checked }),
          });
        })
      );
      listView.querySelectorAll('[data-del-task]').forEach((btn) =>
        btn.addEventListener('click', async () => {
          await api(`/api/tasks/${encodeURIComponent(btn.dataset.delTask)}`, { method: 'DELETE' });
          await refresh();
        })
      );
      listView.querySelectorAll('[data-unstick-task]').forEach((btn) =>
        btn.addEventListener('click', async () => {
          const t = state.tasks.find((x) => x.id === btn.dataset.unstickTask);
          if (!t) return;
          switchView('focus');
          $('unstickInput').value = t.title;
          await handleUnstick();
        })
      );
      listView.querySelectorAll('[data-triage-task]').forEach((btn) =>
        btn.addEventListener('click', async () => {
          btn.disabled = true;
          try {
            const res = await api(`/api/tasks/${encodeURIComponent(btn.dataset.triageTask)}/triage`, { method: 'POST' });
            await refresh();
            toast(`Prism triaged → ${QUAD_META[res.triage.quadrant] || res.triage.quadrant}`, 'success');
          } catch (err) {
            toast(err.message, 'error');
          } finally {
            btn.disabled = false;
          }
        })
      );
    } else {
      matrixView.innerHTML = Object.entries(QUAD_META).map(([k, lbl]) => {
        const items = filtered.filter((t) => t.quadrant === k);
        return `
          <div class="quad-card">
            <div class="quad-title"><span>${lbl}</span><span class="badge ${k}">${items.length}</span></div>
            <div class="quad-items">
              ${items.length ? items.map((t) => `<div class="mini-task"><strong>${esc(t.title)}</strong><div class="muted small">${t.estimate_min}m · ${esc(t.due_date || '—')}</div></div>`).join('') : '<div class="muted small">Empty</div>'}
            </div>
          </div>`;
      }).join('');
    }
  }

  // ── Artifacts ───────────────────────────────────────────────────────────────
  function renderArtifacts() {
    const grid = $('artifactsGrid');
    if (!state.runs.length) {
      grid.innerHTML = `<div class="card" style="padding:28px;">No artifacts generated yet. Run the agent from Dispatch.</div>`;
      return;
    }
    grid.innerHTML = state.runs.map((r) => `
      <div class="art-card">
        <div class="card-head">
          <h2>${esc(r.artifact_title)}</h2>
          <div class="btn-group">
            <button type="button" class="btn btn-ghost btn-sm" data-copy-art="${esc(r.id)}">Copy</button>
            <button type="button" class="btn btn-ghost btn-sm" data-del-art="${esc(r.id)}">×</button>
          </div>
        </div>
        <pre class="art-body">${esc(r.artifact_content)}</pre>
      </div>`).join('');
    grid.querySelectorAll('[data-copy-art]').forEach((btn) =>
      btn.addEventListener('click', () => {
        const r = state.runs.find((x) => x.id === btn.dataset.copyArt);
        if (r) { navigator.clipboard?.writeText(r.artifact_content); toast('Copied to clipboard.', 'success'); }
      })
    );
    grid.querySelectorAll('[data-del-art]').forEach((btn) =>
      btn.addEventListener('click', async () => {
        await api(`/api/runs/${encodeURIComponent(btn.dataset.delArt)}`, { method: 'DELETE' });
        await refresh();
      })
    );
  }

  // ── Day Planner ─────────────────────────────────────────────────────────────
  async function buildDayPlan() {
    const btn = $('buildPlanBtn');
    setBusy(btn, true);
    try {
      const res = await api('/api/daily-plan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          start_hour: $('planStartInput').value.trim() || '09:00',
          end_hour: $('planEndInput').value.trim() || '18:00',
          energy_profile: $('planEnergySelect').value,
        }),
      });
      $('planSummaryText').textContent = res.summary || 'Schedule ready.';
      $('planTimeline').innerHTML = (res.blocks || []).map((b) => `
        <div class="block-row ${esc(b.type || 'deep')}">
          <span class="block-time">${esc(b.time)}</span>
          <div><strong>${esc(b.title)}</strong><div class="muted small">${esc(b.note || '')}</div></div>
          <span class="badge">${esc(b.type || 'focus')}</span>
        </div>`).join('');
      toast('Day plan generated.', 'success');
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setBusy(btn, false);
    }
  }

  // ── Focus Timer & Unstick ───────────────────────────────────────────────────
  function renderTimer() {
    const m = String(Math.floor(state.timerSec / 60)).padStart(2, '0');
    const s = String(state.timerSec % 60).padStart(2, '0');
    $('timerDisplay').textContent = `${m}:${s}`;
  }

  async function handleUnstick() {
    const task = $('unstickInput').value.trim();
    if (!task) return;
    const btn = $('unstickBtn');
    setBusy(btn, true);
    try {
      const res = await api('/api/unstick', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task }),
      });
      $('unstickResult').innerHTML = `
        <div class="unstick-step"><strong>90-Second First Step</strong><p style="margin:4px 0 0;">${esc(res.starter_step)}</p></div>
        <div class="small muted"><strong>Reframe:</strong> ${esc(res.blocker_reframe)}</div>
        <div class="small muted"><strong>Then:</strong> ${esc(res.next_step)}</div>`;
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      setBusy(btn, false);
    }
  }

  async function playBriefing() {
    const top = state.tasks.find((t) => t.status === 'open' && t.quadrant === 'do_now') || state.tasks.find((t) => t.status === 'open');
    const text = top
      ? `Good focus session ahead. Your top priority is: ${top.title}. Start with the smallest concrete step and keep the next 25 minutes distraction-free.`
      : 'Your task queue is clear. Use this time for deep reflection or planning tomorrow.';
    const speaker = $('briefingSpeakerSelect')?.value || 'shubh_en_narration';
    const lang = speaker.includes('enhi') ? 'hi-IN' : 'en-IN';
    try {
      const res = await api('/api/briefing-audio', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, language_code: lang, speaker }),
      });
      const a = $('briefingAudio');
      const mime = res.format === 'mp3' ? 'audio/mpeg' : 'audio/wav';
      a.classList.remove('hidden');
      a.src = `data:${mime};base64,${res.audio_base64}`;
      a.play().catch(() => {});
      toast(`Playing via ${res.model || 'bulbul:v4-flash'}${res.cache_hit ? ' (cached)' : ''}.`, 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function handleTranslateArtifact() {
    const target = $('translateLangSelect').value;
    const baseText = state.activeArtifact.originalContent || state.activeArtifact.content;
    if (!baseText) return;
    if (!target) {
      state.activeArtifact.content = baseText;
      $('artifactBody').textContent = baseText;
      return;
    }
    try {
      $('artifactBody').textContent = 'Translating with Sarvam Mayura…';
      const res = await api('/api/translate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: baseText, target_language_code: target, mode: 'formal' }),
      });
      state.activeArtifact.content = res.translated_text;
      $('artifactBody').textContent = res.translated_text;
      toast(`Translated to ${target} via ${res.model}.`, 'success');
    } catch (err) {
      $('artifactBody').textContent = baseText;
      toast(err.message, 'error');
    }
  }

  async function handleSpeakArtifact() {
    const text = (state.activeArtifact.content || '').trim();
    if (!text) return toast('Generate a deliverable first.', 'error');
    const lang = $('translateLangSelect').value || 'en-IN';
    const speaker = lang === 'hi-IN' ? 'shubh_hi_customer' : 'shubh_en_narration';
    try {
      const res = await api('/api/briefing-audio', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: text.slice(0, 1200), language_code: lang, speaker }),
      });
      const a = $('deliverableAudio');
      const mime = res.format === 'mp3' ? 'audio/mpeg' : 'audio/wav';
      a.classList.remove('hidden');
      a.src = `data:${mime};base64,${res.audio_base64}`;
      a.play().catch(() => {});
      toast(`Speaking deliverable (${res.model || 'bulbul:v4-flash'}).`, 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  // ── Analytics ───────────────────────────────────────────────────────────────
  async function loadAnalytics() {
    const data = await api('/api/analytics');
    const k = data.kpis || {};
    $('analyticsKpis').innerHTML = [
      ['Focus Hours', k.total_focus_hours],
      ['Sessions', k.total_sessions],
      ['Active Streak', `${k.streak_days}d`],
      ['Completed', k.completed_tasks],
      ['Open Tasks', k.open_tasks],
      ['Artifacts', k.artifacts],
    ].map(([l, v]) => `<div class="kpi-card"><div class="kpi-val">${esc(v)}</div><div class="kpi-lbl">${esc(l)}</div></div>`).join('');

    $('heatmapGrid').innerHTML = (data.heatmap || [])
      .map((d) => `<i class="hm-cell hm-${d.level}" title="${d.date}: ${d.minutes}m"></i>`).join('');

    const vel = data.velocity || [];
    const maxM = Math.max(30, ...vel.map((x) => x.minutes));
    $('velocitySvg').innerHTML = vel.map((d, i) => {
      const h = Math.max(3, Math.round((d.minutes / maxM) * 125));
      const x = 14 + i * 31;
      const y = 145 - h;
      return `<rect x="${x}" y="${y}" width="21" height="${h}" rx="4" fill="var(--accent)" opacity="0.88"/><text x="${x + 10.5}" y="164" text-anchor="middle" font-size="10" fill="var(--muted)" font-family="JetBrains Mono">${esc(d.label)}</text>`;
    }).join('');

    const q = data.quadrants || {};
    const total = Math.max(1, Object.values(q).reduce((acc, v) => acc + v.open + v.done, 0));
    $('quadrantBars').innerHTML = Object.entries(QUAD_META).map(([key, label]) => {
      const cnt = (q[key]?.open || 0) + (q[key]?.done || 0);
      const pct = Math.round((cnt / total) * 100);
      return `<div class="qbar-row"><span>${label}</span><div class="qbar-track"><div class="qbar-fill" style="width:${pct}%"></div></div><span class="mono muted">${cnt}</span></div>`;
    }).join('');
  }

  // ── Command Palette (⌘K) ────────────────────────────────────────────────────
  function initPalette() {
    const open = () => { $('cmdModal').classList.remove('hidden'); $('cmdInput').focus(); run(''); };
    $('openCmdBtn').addEventListener('click', open);
    document.addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); open(); }
      if (e.key === 'Escape') { $('cmdModal').classList.add('hidden'); $('taskModal').classList.add('hidden'); $('tutorialModal').classList.add('hidden'); }
    });
    let t = null;
    $('cmdInput').addEventListener('input', (e) => { clearTimeout(t); t = setTimeout(() => run(e.target.value.trim()), 150); });

    async function run(q) {
      const box = $('cmdResults');
      if (!q) {
        const jumps = [['Dispatch', 'Run the task agent', 'dispatch'], ['Tasks', 'List & Eisenhower matrix', 'tasks'], ['Artifacts', 'Saved emails & briefs', 'artifacts'], ['Day Planner', 'Build today’s schedule', 'planner'], ['Focus Timer', '25m deep work sprint', 'focus'], ['Analytics', 'Heatmap & velocity', 'analytics']];
        box.innerHTML = jumps.map(([t, s, v]) => `<button type="button" class="cmd-item" data-jump="${v}"><div><strong>${t}</strong><small>${s}</small></div><span>→</span></button>`).join('');
        box.querySelectorAll('[data-jump]').forEach((el) => el.addEventListener('click', () => { switchView(el.dataset.jump); $('cmdModal').classList.add('hidden'); }));
        return;
      }
      const res = await api(`/api/search?q=${encodeURIComponent(q)}`);
      box.innerHTML = (res.results || []).length
        ? res.results.map((r) => `<button type="button" class="cmd-item" data-rk="${esc(r.kind)}"><div><strong>${esc(r.title)}</strong><small>${esc(String(r.snippet || '').replace(/<[^>]+>/g, ''))}</small></div><span class="badge">${esc(r.kind)}</span></button>`).join('')
        : `<div class="muted small" style="padding:12px;">No matches found.</div>`;
      box.querySelectorAll('[data-rk]').forEach((el) => el.addEventListener('click', () => { switchView(el.dataset.rk === 'artifact' ? 'artifacts' : 'tasks'); $('cmdModal').classList.add('hidden'); }));
    }
  }

  function bind() {
    document.querySelectorAll('.nav-item').forEach((n) => n.addEventListener('click', () => switchView(n.dataset.view)));
    document.querySelectorAll('.chip[data-tpl]').forEach((c) => c.addEventListener('click', () => { $('goalInput').value = c.dataset.tpl; $('goalInput').focus(); }));
    $('dispatchForm').addEventListener('submit', runAgent);
    $('dictateBtn').addEventListener('click', toggleDictate);
    $('translateLangSelect').addEventListener('change', handleTranslateArtifact);
    $('speakArtifactBtn').addEventListener('click', handleSpeakArtifact);
    $('copyArtifactBtn').addEventListener('click', () => {
      if (state.activeArtifact.content) { navigator.clipboard?.writeText(state.activeArtifact.content); toast('Copied deliverable.', 'success'); }
    });
    $('downloadArtifactBtn').addEventListener('click', () => {
      if (!state.activeArtifact.content) return;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([state.activeArtifact.content], { type: 'text/plain' }));
      a.download = 'karya-artifact.txt';
      a.click();
    });

    document.querySelectorAll('[data-tmode]').forEach((b) => b.addEventListener('click', () => {
      state.taskMode = b.dataset.tmode;
      document.querySelectorAll('[data-tmode]').forEach((x) => x.classList.toggle('active', x === b));
      renderTasks();
    }));
    document.querySelectorAll('[data-tstatus]').forEach((b) => b.addEventListener('click', () => {
      state.taskStatus = b.dataset.tstatus;
      document.querySelectorAll('[data-tstatus]').forEach((x) => x.classList.toggle('active', x === b));
      renderTasks();
    }));

    $('openTaskModalBtn').addEventListener('click', () => $('taskModal').classList.remove('hidden'));
    document.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', () => $(b.dataset.close).classList.add('hidden')));
    $('taskForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      await api('/api/tasks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: $('tfTitle').value.trim(),
          notes: $('tfNotes').value.trim(),
          quadrant: $('tfQuad').value,
          estimate_min: Number($('tfEst').value || 30),
          energy: $('tfEnergy').value,
          due_date: $('tfDue').value,
        }),
      });
      $('taskModal').classList.add('hidden');
      $('taskForm').reset();
      await refresh();
      toast('Task created.', 'success');
    });

    $('buildPlanBtn').addEventListener('click', buildDayPlan);
    $('unstickBtn').addEventListener('click', handleUnstick);
    $('playBriefingBtn').addEventListener('click', playBriefing);

    $('timerPresets').querySelectorAll('.seg').forEach((b) => b.addEventListener('click', () => {
      clearInterval(state.timerId); state.timerId = null;
      state.timerSec = Number(b.dataset.sec);
      state.elapsedSec = 0;
      $('timerToggleBtn').textContent = 'Start Focus';
      $('timerPresets').querySelectorAll('.seg').forEach((x) => x.classList.toggle('active', x === b));
      renderTimer();
    }));
    $('timerToggleBtn').addEventListener('click', () => {
      if (state.timerId) {
        clearInterval(state.timerId); state.timerId = null;
        $('timerToggleBtn').textContent = 'Resume';
      } else {
        $('timerToggleBtn').textContent = 'Pause';
        state.timerId = setInterval(() => {
          if (state.timerSec > 0) { state.timerSec--; state.elapsedSec++; renderTimer(); }
          else { clearInterval(state.timerId); state.timerId = null; toast('Focus session complete.', 'success'); }
        }, 1000);
      }
    });
    $('timerResetBtn').addEventListener('click', () => {
      clearInterval(state.timerId); state.timerId = null;
      state.timerSec = 1500; state.elapsedSec = 0;
      $('timerToggleBtn').textContent = 'Start Focus';
      renderTimer();
    });
    $('timerLogBtn').addEventListener('click', async () => {
      const mins = Math.max(1, Math.round(state.elapsedSec / 60) || 25);
      await api('/api/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_id: $('focusTaskSelect').value || null, minutes: mins, note: 'Focus Timer session' }),
      });
      state.elapsedSec = 0;
      await refresh();
      toast(`Logged ${mins}m focus session.`, 'success');
    });
  }

  // ── Interactive Tutorial ────────────────────────────────────────────────────
  function initTutorial() {
    const STEPS = [
      {
        title: 'Welcome to Kārya Executive',
        view: 'dispatch',
        body: `<p>Kārya turns vague goals into finished deliverables and calm, focused execution using <strong>Sarvam AI</strong>.</p>
               <div class="tut-card"><strong>1. Dispatch (Sarvam 105B + Prism)</strong>Describe any outcome in plain words. Sarvam Prism triages priority &amp; procrastination risk, while Sarvam 105B calls the right executive tool (email, checklist, schedule, brief, or plan).</div>`,
      },
      {
        title: 'Speak Naturally in Any Language',
        view: 'dispatch',
        body: `<p>Use <strong>Dictate</strong> next to the composer to capture tasks by voice — even in Hinglish or Indian languages.</p>
               <div class="tut-card"><strong>Dictate v1 + Saaras v4</strong>Filler words and stutters are automatically cleaned with <code>style: clean</code>, and you can pick Auto Lang or any regional language.</div>`,
      },
      {
        title: 'Translate & Listen to Deliverables',
        view: 'dispatch',
        body: `<p>Once a deliverable is generated, use the preview toolbar to act on it immediately.</p>
               <div class="tut-card"><strong>Mayura v1 + Bulbul v4-flash</strong>Translate any email or brief into 10+ Indian languages in one click, or press <strong>Speak</strong> to hear it read aloud.</div>`,
      },
      {
        title: 'Beat Procrastination in 90 Seconds',
        view: 'tasks',
        body: `<p>Your Tasks view supports both a clean <strong>List</strong> and an <strong>Eisenhower Matrix</strong>.</p>
               <div class="tut-card"><strong>Unstick &amp; Re-triage</strong>Stuck on a heavy task? Click <strong>Unstick</strong> on any open task to get a concrete 90-second first step, or <strong>Triage</strong> to re-score it with Sarvam Prism.</div>`,
      },
      {
        title: 'Day Planner, Focus Timer & Search',
        view: 'focus',
        body: `<p>Plan your day around your energy peak, run 25-minute deep-work sprints with a spoken Bulbul briefing, and search everything instantly.</p>
               <div class="tut-kbd-grid">
                 <div class="tut-kbd-item"><span>Command Palette</span><kbd>⌘K / Ctrl+K</kbd></div>
                 <div class="tut-kbd-item"><span>Close Dialog</span><kbd>ESC</kbd></div>
               </div>`,
      },
    ];

    let idx = 0;
    const modal = $('tutorialModal');
    const render = () => {
      const s = STEPS[idx];
      $('tutStepLabel').textContent = `Step ${idx + 1} of ${STEPS.length}`;
      $('tutTitle').textContent = s.title;
      $('tutBody').innerHTML = s.body;
      $('tutDots').innerHTML = STEPS.map((_, i) => `<span class="tut-dot ${i === idx ? 'active' : ''}"></span>`).join('');
      $('tutPrevBtn').disabled = idx === 0;
      $('tutNextBtn').textContent = idx === STEPS.length - 1 ? 'Finish' : 'Next';
      switchView(s.view);
    };

    const open = (startIdx = 0) => {
      idx = startIdx;
      render();
      modal.classList.remove('hidden');
    };
    const close = () => {
      modal.classList.add('hidden');
      localStorage.setItem('karya_exec_tut_seen', '1');
    };

    $('openTutorialBtn').addEventListener('click', () => open(0));
    $('tutPrevBtn').addEventListener('click', () => { if (idx > 0) { idx--; render(); } });
    $('tutNextBtn').addEventListener('click', () => {
      if (idx < STEPS.length - 1) { idx++; render(); }
      else { close(); switchView('dispatch'); }
    });
    $('tutTryBtn').addEventListener('click', () => {
      close();
      switchView('dispatch');
      $('goalInput').value = 'Draft a crisp kickoff email for our Q1 product launch and create a 4-step readiness checklist.';
      $('dispatchForm').requestSubmit();
    });
    modal.querySelectorAll('[data-close="tutorialModal"]').forEach((b) => b.addEventListener('click', close));

    if (!localStorage.getItem('karya_exec_tut_seen')) {
      open(0);
    }
  }

  document.addEventListener('DOMContentLoaded', async () => {
    initTheme();
    bind();
    initPalette();
    initTutorial();
    renderTimer();
    await checkHealth();
    await refresh();
  });
})();
