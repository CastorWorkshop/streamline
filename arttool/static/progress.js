// Live Play progress from /api/progress (server state only; never talks to a TV).
window.FrameProgress = (function () {
  function line(p, withName) {
    const who = withName ? p.name + ': ' : '';
    switch (p.phase) {
      case 'waiting': return { text: `${who}waiting for the other TV…`, frac: 0 };
      case 'starting': return { text: `${who}getting ready…`, frac: 0 };
      case 'uploading':
        if (p.total) return { text: `${who}Uploading ${p.collection} · ${p.done} of ${p.total}`, frac: p.done / p.total };
        return { text: `${who}starting the slideshow…`, frac: 1 };
      case 'settings': case 'done': return { text: `${who}starting the slideshow…`, frac: 1 };
      case 'failed': return { text: `${who}finishing up…`, frac: 1 };
      case 'ok': return { text: p.message || `Playing ${p.collection}`, frac: null, ok: true };
      case 'problem': return { text: p.message || 'Something went wrong.', frac: null, problem: true };
      default: return null;
    }
  }
  function html(l) {
    const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
    const cls = l.problem ? 'problem' : l.ok ? 'ok' : 'running';
    return `<div class="step ${cls}"><span class="ic"></span><span>${esc(l.text)}</span></div>`
      + (l.frac === null ? '' : `<div class="bar"><i style="width:${Math.round(l.frac * 100)}%"></i></div>`);
  }
  // Poll while anything runs; onUpdate(progress, anyRunning). Returns a kick() to poll now.
  function watch(onUpdate, interval) {
    let timer = null;
    async function tick() {
      clearTimeout(timer);
      let d; try { d = await (await fetch('/api/progress', {cache: 'no-store'})).json(); } catch (e) { timer = setTimeout(tick, 5000); return; }
      const running = Object.values(d).some(p => p.running);
      onUpdate(d, running);
      if (running) timer = setTimeout(tick, interval || 1500);
    }
    tick();
    return tick;
  }
  return { line, html, watch };
})();
