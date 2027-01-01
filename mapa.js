// El mapa completo: cada norma con su nombre, por temas. Al elegir una se encienden las que cita y las que la citan.
(async () => {
  const $ = (s) => document.querySelector(s), en = document.documentElement.lang === 'en', t = (a, b) => (en ? b : a);
  const crea = (tag, cls, txt) => { const x = document.createElement(tag); if (cls) x.className = cls; if (txt != null) x.textContent = txt; return x; };
  const llano = (s) => String(s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const mil = (n) => n.toLocaleString(en ? 'en-US' : 'es-PE');
  const raiz = document.body.dataset.raiz;
  let M;
  try { const r = await fetch(raiz + 'mapa.json'); if (!r.ok) throw new Error(r.status); M = await r.json(); } catch (e) { $('#muro').textContent = t('No se pudo cargar el mapa. Recarga la página.', 'The map could not be loaded. Reload the page.'); return; }
  // normas: [id, nombre corto, título, país, artículos, es ley o superior] · citas: [de, a, cuántas] · temas: [es, en, [índices]]
  const { normas: N, citas: D, temas: T, paises: P } = M;
  const pais = Object.fromEntries(P.map((p) => [p.codigo, p]));
  const grado = N.map(() => 0); D.forEach(([a, b, w]) => { grado[a] += w; grado[b] += w; });
  const S = { i: Math.max(0, N.findIndex((n) => n[0] === decodeURIComponent(location.hash.slice(1)))), dir: 'dos', q: '', vista: 'muro', fuera: new Set() };
  if (!location.hash && N.length) S.i = grado.indexOf(Math.max(...grado));
  const junta = (d) => { const m = new Map(); D.forEach(([a, b, w]) => { if (a === S.i && d !== 'la') m.set(b, (m.get(b) || 0) + w); if (b === S.i && d !== 'cita') m.set(a, (m.get(a) || 0) + w); }); return m; };
  const elige = (k) => { S.i = k; S.q = ''; $('#q').value = ''; history.replaceState(null, '', '#' + encodeURIComponent(N[k][0])); pinta(); };
  const segmento = (caja, opciones, actual, al) => {
    caja.replaceChildren(...opciones.map(([id, txt]) => { const b = crea('button', '', txt); b.type = 'button'; b.setAttribute('aria-pressed', id === actual); b.onclick = () => al(id); return b; }));
  };

  // Muro
  const lads = [], cuentas = [];
  $('#muro').replaceChildren(...T.map((tema) => {
    const s = crea('section'), h = crea('h2'), c = crea('span'); h.append(crea('span', '', tema[en ? 1 : 0]), c); s.append(h); cuentas.push([c, tema[2]]);
    tema[2].forEach((k) => {
      const n = N[k], b = crea('button', 'lad' + (n[5] ? '' : ' menor')); b.type = 'button'; b.title = n[2]; b.style.setProperty('--c', pais[n[3]].color); b.style.setProperty('--sobre', pais[n[3]].sobre);
      b.append(crea('span', '', n[1]), crea('b')); b.onclick = () => elige(k); lads[k] = b; s.append(b);
    });
    return s;
  }));

  // Red: se calcula al abrirla. Las que se citan se acercan; ningún cuadrado tapa a otro.
  let nodos = null;
  const W = 1240, H = 780, NS = 'http://www.w3.org/2000/svg';
  const svg = (tag, at) => { const x = document.createElementNS(NS, tag); Object.entries(at).forEach(([k, v]) => x.setAttribute(k, v)); return x; };
  function acomoda() {
    const n = N.length, unida = grado.map((g) => g > 0), pares = new Map(); D.forEach(([a, b, w]) => { const k = a < b ? a + ',' + b : b + ',' + a; pares.set(k, (pares.get(k) || 0) + w); });
    const E = [...pares].map(([k, w]) => [...k.split(',').map(Number), w]), lado = grado.map((g) => Math.min(80, 10 + 4.6 * Math.sqrt(g)) * Math.min(1, Math.sqrt(150 / n)));
    const X = N.map((_, i) => W / 2 + Math.cos(i * 2.4) * 16 * Math.sqrt(i + 1) * 2.4), Y = N.map((_, i) => H / 2 + Math.sin(i * 2.4) * 10 * Math.sqrt(i + 1) * 2.4), ideal = Math.sqrt((W * H) / n) * .8, vueltas = n > 900 ? 60 : 260;
    for (let v = 0; v < vueltas; v++) {
      const dx = new Float64Array(n), dy = new Float64Array(n), calor = 26 * (1 - v / vueltas) + 1;
      for (let i = 0; i < n; i++) if (unida[i]) for (let j = 0; j < i; j++) if (unida[j]) { let x = X[i] - X[j], y = Y[i] - Y[j]; const d2 = Math.max(9, x * x + y * y), f = ideal * ideal / d2; x *= f; y *= f; dx[i] += x; dy[i] += y; dx[j] -= x; dy[j] -= y; }
      E.forEach(([a, b, w]) => { const x = X[a] - X[b], y = Y[a] - Y[b], f = Math.hypot(x, y) / ideal * Math.min(1.6, .35 + Math.log1p(w) * .3); dx[a] -= x * f; dy[a] -= y * f; dx[b] += x * f; dy[b] += y * f; });
      for (let i = 0; i < n; i++) { dx[i] += (W / 2 - X[i]) * .32; dy[i] += (H / 2 - Y[i]) * .62; const d = Math.hypot(dx[i], dy[i]) || 1, m = Math.min(d, calor); X[i] += dx[i] / d * m; Y[i] += dy[i] / d * m; }
    }
    // El encuadre lo dan las normas que se citan; las sueltas van en fila al pie
    const ks = X.map((_, i) => i).filter((i) => unida[i]), ext = (v) => { const o = ks.map((i) => v[i]).sort((a, b) => a - b); return [o[Math.floor(o.length * .02)], o[Math.ceil(o.length * .98) - 1]]; };
    const [x0, x1] = ext(X), [y0, y1] = ext(Y); let suelta = 0;
    for (let i = 0; i < n; i++) { X[i] = 60 + (X[i] - x0) / (x1 - x0 || 1) * (W - 120); Y[i] = 50 + (Y[i] - y0) / (y1 - y0 || 1) * (H - 170); if (!unida[i]) { X[i] = 24 + 26 * suelta++; Y[i] = H - 40; } }
    for (let v = 0; v < 160; v++) { let choca = false;
      for (let i = 0; i < n; i++) for (let j = 0; j < i; j++) { const s = (lado[i] + lado[j]) / 2 + 5, x = X[i] - X[j], y = Y[i] - Y[j], ox = s - Math.abs(x), oy = s - Math.abs(y); if (ox > 0 && oy > 0) { choca = true; if (ox < oy) { const m = ox / 2 * (x < 0 ? -1 : 1); X[i] += m; X[j] -= m; } else { const m = oy / 2 * (y < 0 ? -1 : 1); Y[i] += m; Y[j] -= m; } } }
      for (let i = 0; i < n; i++) { X[i] = Math.min(W - lado[i] / 2 - 4, Math.max(lado[i] / 2 + 4, X[i])); Y[i] = Math.min(H - lado[i] / 2 - 26, Math.max(lado[i] / 2 + 4, Y[i])); }
      if (!choca) break; }
    const fondo = svg('path', { stroke: '#A09C92', fill: 'none', d: E.map(([a, b]) => `M${X[a].toFixed(1)} ${Y[a].toFixed(1)}L${X[b].toFixed(1)} ${Y[b].toFixed(1)}`).join('') });
    const hilos = svg('path', { stroke: '#121211', 'stroke-width': 3, fill: 'none' }), rotulos = svg('g', {}), dibujo = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('Red de citas entre normas', 'Network of citations between laws') });
    const cajas = N.map((d, k) => { const r = svg('rect', { x: X[k] - lado[k] / 2, y: Y[k] - lado[k] / 2, width: lado[k], height: lado[k], fill: pais[d[3]].color }); const tt = svg('title', {}); tt.textContent = d[2]; r.append(tt); r.addEventListener('click', () => elige(k)); return r; });
    dibujo.append(fondo, hilos, ...cajas, rotulos); $('#red').replaceChildren(dibujo);
    nodos = { X, Y, lado, hilos, rotulos, cajas };
  }

  function pinta() {
    const V = junta(S.dir), busca = llano(S.q.trim()), fuera = (k) => S.fuera.has(N[k][3]);
    const sirve = (k) => !fuera(k) && (!busca || llano(N[k][1] + ' ' + N[k][2] + ' ' + N[k][0]).includes(busca));
    const orden = [...V].filter(([k]) => !fuera(k)).sort((a, b) => b[1] - a[1]), n = N[S.i];
    lads.forEach((b, k) => {
      const yo = k === S.i, luz = !busca && V.has(k) && !fuera(k);
      b.classList.toggle('luz', luz && !yo); b.classList.toggle('halla', Boolean(busca) && sirve(k)); b.classList.toggle('apaga', !yo && (fuera(k) || (Boolean(busca) && !sirve(k))));
      b.setAttribute('aria-pressed', yo); b.lastChild.textContent = luz && !yo ? V.get(k) : '';
    });
    cuentas.forEach(([c, ks]) => { const luces = busca ? 0 : ks.filter((k) => V.has(k) && !fuera(k)).length; c.textContent = luces ? luces + t(' de ', ' of ') + ks.length : ''; });
    $('#sel h2').textContent = n[2]; $('#sel p').textContent = pais[n[3]][en ? 'en' : 'nombre'] + ', ' + mil(n[4]) + t(' artículos', ' articles');
    segmento($('#dir'), [['dos', t('Todas ', 'All ') + junta('dos').size], ['cita', t('Cita a ', 'Cites ') + junta('cita').size], ['la', t('La citan ', 'Cited by ') + junta('la').size]], S.dir, (d) => { S.dir = d; pinta(); });
    $('#vecinas').replaceChildren(...orden.slice(0, 7).map(([k, w]) => { const b = crea('button', 'vec'); b.type = 'button'; b.append(crea('span', '', N[k][1]), crea('b', '', w)); b.onclick = () => elige(k); return b; }));
    $('#mas').textContent = orden.length > 7 ? t(`Y ${orden.length - 7} más, encendidas al lado.`, `And ${orden.length - 7} more, lit up alongside.`) : orden.length ? '' : t('Ninguna por ahora.', 'None so far.');
    $('#leer').href = document.body.dataset.buscar + '#n=' + encodeURIComponent(n[0]); $('#dentro').href = document.body.dataset.buscar + '#g=' + encodeURIComponent(n[0]);
    segmento($('#vista'), [['muro', t('Por temas', 'By topic')], ['red', t('Toda la red', 'Whole network')]], S.vista, (v) => { S.vista = v; pinta(); });
    $('#muro').hidden = S.vista !== 'muro'; $('#red').hidden = S.vista !== 'red';
    $('#nota').textContent = S.vista === 'muro' ? t('En negrita, constituciones, tratados y leyes. El número dice cuántas citas hay.', 'In bold, constitutions, treaties and statutes. The number counts the citations.')
      : t('Más grande, más citas. Cada línea une dos normas que se citan.', 'The bigger, the more citations. Each line joins two laws that cite each other.');
    if (S.vista === 'red') {
      if (!nodos) acomoda();
      const { X, Y, lado, hilos, rotulos, cajas } = nodos;
      cajas.forEach((r, k) => { const yo = k === S.i; r.style.opacity = !sirve(k) ? .12 : busca || yo || V.has(k) ? 1 : .42; r.setAttribute('stroke', yo ? '#121211' : 'none'); r.setAttribute('stroke-width', 4); });
      hilos.setAttribute('d', orden.map(([k]) => `M${X[S.i]} ${Y[S.i]}L${X[k]} ${Y[k]}`).join(''));
      rotulos.replaceChildren(); const puestos = [];
      [S.i, ...orden.slice(0, 8).map((x) => x[0])].forEach((k) => {
        const x = svg('text', { 'text-anchor': 'middle' }), f = svg('rect', { fill: '#121211', 'pointer-events': 'none' }); x.textContent = N[k][1]; rotulos.append(f, x);
        const w = x.getBBox().width + 10, cx = Math.min(W - w / 2 - 2, Math.max(w / 2 + 2, X[k])), y = Y[k] + lado[k] / 2 + 3;
        if (k !== S.i && puestos.some((p) => Math.abs(p[0] - cx) < (p[2] + w) / 2 + 2 && Math.abs(p[1] - y) < 22)) { f.remove(); x.remove(); return; }
        puestos.push([cx, y, w]); f.setAttribute('x', cx - w / 2); f.setAttribute('y', y); f.setAttribute('width', w); f.setAttribute('height', 20); x.setAttribute('x', cx); x.setAttribute('y', y + 14.5);
      });
    }
  }
  $('#paises').replaceChildren(...P.map((p) => { const b = crea('button'), i = crea('i'); b.type = 'button'; b.style.setProperty('--c', p.color); b.append(i, p[en ? 'en' : 'nombre']); b.setAttribute('aria-pressed', true);
    b.onclick = () => { S.fuera.has(p.codigo) ? S.fuera.delete(p.codigo) : S.fuera.add(p.codigo); b.setAttribute('aria-pressed', !S.fuera.has(p.codigo)); pinta(); }; return b; }));
  $('#q').oninput = (e) => { S.q = e.target.value; const b = llano(S.q.trim()); const k = b ? N.findIndex((n) => !S.fuera.has(n[3]) && llano(n[1] + ' ' + n[2] + ' ' + n[0]).includes(b)) : -1; if (k >= 0) S.i = k; pinta(); };
  if (N.length) pinta();
})();
