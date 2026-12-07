/* =========================================================
   MODO DEMONSTRAÇÃO dos sistemas da Termica
   Substitui o servidor (Flask/SQLite) por dados FICTÍCIOS.
   Nada é salvo: botões que gravam só mostram um aviso.
   Uso: window.DEMO = 'crono' | 'ferramentaria' | 'relatorio'
========================================================= */
(() => {
  const SIS = window.DEMO;
  const pad = n => String(n).padStart(2, '0');
  const sec = t => t.split(':').reduce((a, x) => a * 60 + +x, 0);
  const hms = s => `${pad(Math.floor(s / 3600) % 24)}:${pad(Math.floor(s % 3600 / 60))}:${pad(s % 60)}`;
  const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const HOJE = iso(new Date());
  const T_LOAD = Date.now(), AGORA0 = sec('10:42:15');
  const agoraSec = () => AGORA0 + Math.floor((Date.now() - T_LOAD) / 1000);
  const diasAtras = n => { const d = new Date(); d.setDate(d.getDate() - n); return iso(d); };

  /* ---------- aviso ---------- */
  let toastEl, toastT;
  function aviso(msg) {
    if (!toastEl) {
      toastEl = document.createElement('div');
      toastEl.style.cssText = 'position:fixed;left:50%;bottom:18px;transform:translateX(-50%);z-index:99999;background:#25040a;color:#fff;padding:12px 18px;border-left:5px solid #d23b1c;font:15px/1.4 system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.35);max-width:92vw;display:none';
      document.body.appendChild(toastEl);
    }
    toastEl.textContent = msg || 'Demonstração: os dados são fictícios e nada é salvo.';
    toastEl.style.display = 'block';
    clearTimeout(toastT);
    toastT = setTimeout(() => toastEl.style.display = 'none', 3200);
  }
  window.demoAviso = aviso;
  window.open = () => { aviso('Demonstração: o PDF só é gerado no sistema real.'); return null; };

  document.addEventListener('DOMContentLoaded', () => {
    const f = document.createElement('div');
    f.textContent = 'DEMONSTRAÇÃO · dados fictícios · nada é salvo';
    f.style.cssText = 'background:#f3e3a6;color:#25040a;text-align:center;font:600 12px/1 system-ui,sans-serif;letter-spacing:.12em;padding:7px 8px;text-transform:uppercase';
    document.body.insertBefore(f, document.body.firstChild);
  });
  // links que levariam a páginas que só existem no sistema real
  document.addEventListener('click', e => {
    const a = e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    const h = a.getAttribute('href');
    if (/^\/(exportar|admin|pdf|login)/.test(h)) { e.preventDefault(); aviso('Demonstração: esta função só existe no sistema real.'); }
  }, true);

  /* ---------- dados: cronoanálise ---------- */
  const MOTIVOS = ['Pausa pessoal', 'Café/Lanche', 'Solicitação de material', 'Retirada de material', 'Desvio de foco', 'Manutenção de máquina', 'Aguardando gestão', 'Não identificado', 'Início/Término de serviço', 'Aguardando liberação/Inspeção', 'Troca de EPI', 'Reunião/Treinamento', 'Aguardando serviço', 'Aguardando documentação'];
  const OPER = [
    { id: 1, nome: 'Marcos Oliveira', processo: 'Soldagem', ent: '06:55:02', op: 'OP 4821', opIni: '06:58:00', maq: 'Bancada de solda 1' },
    { id: 2, nome: 'Rafael Souza', processo: 'Torno CNC', ent: '06:58:41', op: 'OP 4830', opIni: '07:05:00', maq: 'Torno CNC 3' },
    { id: 3, nome: 'João Pedro Lima', processo: 'Soldagem', ent: '07:02:19', op: 'OP 4821', opIni: '07:10:00', maq: 'Bancada de solda 2' },
    { id: 4, nome: 'André Barbosa', processo: 'Fresagem', ent: '07:04:33', op: 'OP 4835', opIni: '07:10:00', maq: 'Fresadora 1' },
    { id: 5, nome: 'Thiago Martins', processo: 'Torno convencional', ent: '07:10:08', op: 'OP 4830', opIni: '07:20:00', maq: 'Torno 5', maq0: 'Torno 2', maqTroca: '09:30:00' },
    { id: 6, nome: 'Lucas Ferreira', processo: 'Furação', ent: '07:12:47', op: 'OP 4842', opIni: '07:25:00', maq: 'Furadeira radial' },
    { id: 7, nome: 'Diego Almeida', processo: 'Soldagem', ent: '07:58:20', op: 'OP 4821', opIni: '08:05:00', maq: 'Bancada de solda 3' },
    { id: 8, nome: 'Paulo Ribeiro', processo: 'Retífica', ent: '07:01:12', op: 'OP 4851', opIni: '07:08:00', opFim: '10:30:00', op2: 'OP 4855', op2Ini: '10:30:00', maq: 'Retífica 1' }
  ];
  // [id, turno, op, inicio, fim|null, motivo]
  const PAUSAS = [
    [1, 1, 'OP 4821', '08:12:10', '08:19:40', 'Pausa pessoal'],
    [2, 1, 'OP 4821', '09:30:05', '09:41:20', 'Retirada de material'],
    [3, 2, 'OP 4830', '08:40:00', '08:44:15', 'Café/Lanche'],
    [4, 2, 'OP 4830', '10:05:30', '10:12:00', 'Solicitação de material'],
    [5, 3, 'OP 4821', '09:05:12', '09:09:50', 'Pausa pessoal'],
    [6, 4, 'OP 4835', '09:48:00', '10:01:30', 'Manutenção de máquina'],
    [7, 5, 'OP 4830', '08:55:20', '09:02:00', 'Retirada de material'],
    [8, 6, 'OP 4842', '10:20:00', '10:26:40', 'Pausa pessoal'],
    [9, 8, 'OP 4851', '09:15:00', '09:22:30', 'Café/Lanche'],
    [10, 7, 'OP 4821', '10:31:05', null, 'Aguardando liberação/Inspeção'],
    [11, 3, 'OP 4821', '10:25:30', null, 'Solicitação de material']
  ];
  function diaCrono(data) {
    const base = { data, hoje: HOJE, agora: hms(agoraSec()), usuario: 'Demonstração', motivos: MOTIVOS, alerta_min: 15 };
    if (data !== HOJE) return { ...base, turnos: [], pausas: [], ops: [], maquinas: [] };
    const ag = agoraSec();
    const ps = PAUSAS.map(([id, t, os, ini, fim, motivo]) => {
      const o = OPER.find(x => x.id === t);
      return { id, turno_id: t, nome: o.nome, processo: o.processo, os, inicio: ini, fim, dur: (fim ? sec(fim) : ag) - sec(ini), motivo };
    });
    const turnos = OPER.map(o => {
      const pau = ps.filter(p => p.turno_id === o.id).reduce((a, p) => a + p.dur, 0);
      return { id: o.id, nome: o.nome, processo: o.processo, entrada: o.ent, saida_almoco: null, volta_almoco: null, saida_final: null, pau, trab: ag - sec(o.ent) - pau };
    });
    const ops = [], maquinas = [];
    let oi = 1, mi = 1;
    OPER.forEach(o => {
      const nm = { turno_id: o.id, nome: o.nome, processo: o.processo };
      ops.push({ id: oi++, ...nm, op: o.op, inicio: o.opIni, fim: o.opFim || null, dur: (o.opFim ? sec(o.opFim) : ag) - sec(o.opIni) });
      if (o.op2) ops.push({ id: oi++, ...nm, op: o.op2, inicio: o.op2Ini, fim: null, dur: ag - sec(o.op2Ini) });
      if (o.maq0) {
        maquinas.push({ id: mi++, ...nm, maquina: o.maq0, inicio: o.ent, fim: o.maqTroca, saida_final: null, dur: sec(o.maqTroca) - sec(o.ent) });
        maquinas.push({ id: mi++, ...nm, maquina: o.maq, inicio: o.maqTroca, fim: null, saida_final: null, dur: ag - sec(o.maqTroca) });
      } else maquinas.push({ id: mi++, ...nm, maquina: o.maq, inicio: o.ent, fim: null, saida_final: null, dur: ag - sec(o.ent) });
    });
    return { ...base, turnos, pausas: ps, ops, maquinas };
  }
  function seed(str) { let h = 2166136261; for (const c of str) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); } return () => { h ^= h << 13; h ^= h >>> 17; h ^= h << 5; return ((h >>> 0) % 10000) / 10000; }; }
  function operadorMes(nome, mes) {
    const hoje = new Date(), [Y, M] = mes.split('-').map(Number), rnd = seed(nome + mes), L = [];
    let dias = 0;
    for (let d = 1; d <= 31; d++) {
      const dt = new Date(Y, M - 1, d);
      if (dt.getMonth() !== M - 1 || dt.getDay() === 0 || dt.getDay() === 6 || dt > hoje) continue;
      dias++;
      const n = 2 + Math.floor(rnd() * 3);
      for (let i = 0; i < n; i++) {
        const ini = 7 * 3600 + Math.floor(rnd() * 9 * 3600 * 0.85), dur = 120 + Math.floor(rnd() * 780);
        L.push({ data: `${mes}-${pad(d)}`, inicio: hms(ini), fim: hms(ini + dur), dur, os: 'OP ' + (4800 + Math.floor(rnd() * 70)), motivo: MOTIVOS[Math.floor(rnd() * 8)] });
      }
    }
    return { mes, dias_trab: dias, pausas: L };
  }

  /* ---------- dados: ferramentaria ---------- */
  const SAIDAS = [
    [1, '07:41:12', 'Rafael Souza', 'OP 4830', 'Torno CNC 3', 'Pastilha CNMG 120408', 3, 'Quebra'],
    [2, '08:03:40', 'André Barbosa', 'OP 4835', 'Fresadora 1', 'Fresa de topo 16 mm', 1, 'Afiação'],
    [3, '08:27:05', 'Thiago Martins', 'OP 4830', 'Torno 2', 'Bedame 3 mm', 1, 'Quebra'],
    [4, '08:55:33', 'Lucas Ferreira', 'OP 4842', 'Furadeira radial', 'Broca Ø13', 2, 'Afiação'],
    [5, '09:10:18', 'Rafael Souza', 'OP 4830', 'Torno CNC 3', 'Pastilha SNMG 150612', 2, 'Outro', 'Desgaste do inserto'],
    [6, '09:42:50', 'Paulo Ribeiro', 'OP 4851', 'Retífica 1', 'Rebolo 250 mm', 1, 'Outro', 'Dressagem do rebolo'],
    [7, '10:15:27', 'André Barbosa', 'OP 4835', 'Fresadora 1', 'Fresa de topo 12 mm', 2, 'Quebra'],
    [8, '10:30:44', 'Thiago Martins', 'OP 4830', 'Torno 5', 'Pastilha TNMG 160408', 4, 'Afiação']
  ].map(([id, hora, colaborador, op, recurso, ferramenta, qtd, motivo, motivo_outro]) => ({ id, hora, colaborador, op, recurso, ferramenta, qtd, motivo, motivo_outro: motivo_outro || '' }));
  const RECURSOS = ['Bancada de solda 1', 'Fresadora 1', 'Furadeira radial', 'Retífica 1', 'Torno 2', 'Torno 5', 'Torno CNC 3'];

  /* ---------- dados: relatório de atividades ---------- */
  const PECAS = [
    { id: 'p1', name: 'EIXO ESCALONADO Ø80 X 600', desc: 'AÇO SAE 1045', acts: [{ n: 'Montagem do dispositivo', a: 60, b: 90 }, { n: 'Usinagem do Ø externo', a: 180, b: 240 }, { n: 'Usinagem do rasgo de chaveta', a: 90, b: 120 }, { n: 'Acabamento', a: 60, b: 60 }, { n: 'Inspeção final', a: 30, b: 30 }], mats: [{ n: 'PASTILHA CNMG 120408', q: '4' }, { n: 'BROCA DE CENTRO', q: '1' }] },
    { id: 'p2', name: 'CAMISA 78" COM FRISOS', desc: '40 FRISOS DE 1/2" · FERRO FUNDIDO', acts: [{ n: 'Montagem do dispositivo', a: 60, b: 120 }, { n: 'Usinagem do Ø externo', a: 420, b: 600 }, { n: 'Usinagem da face', a: 240, b: 300 }, { n: 'Desbaste dos frisos', a: 600, b: 720 }, { n: 'Acabamento dos frisos', a: 300, b: 300 }, { n: 'Usinagem do Ø interno', a: 360, b: 420 }], mats: [{ n: 'PASTILHA XNMJ 151380', q: '2' }, { n: 'PASTILHA SNMA 190616', q: '6' }, { n: 'MACHO', q: '2' }] },
    { id: 'p3', name: 'FLANGE Ø300 COM FUROS', desc: 'AÇO CARBONO', acts: [{ n: 'Montagem do dispositivo', a: 45, b: 60 }, { n: 'Facear e tornear', a: 90, b: 90 }, { n: 'Furação', a: 150, b: 180 }, { n: 'Acabamento', a: 60, b: 60 }], mats: [{ n: 'BROCA Ø18', q: '3' }] }
  ];
  const rel = (id, dias, op, peca, maq, operador, tr, qb, atual, r) => {
    const p = PECAS.find(x => x.name === peca);
    return { id, data: diasAtras(dias), op, cliente: 'Usina Modelo S.A.', peca, produto: p.desc.split(' · ')[0] === p.desc ? p.name : p.name, maquina: maq, operador, trocadas: tr, quebra: qb, atual, obs: '', imgs: [], n: p.acts.map(a => a.n), p: p.acts.map(a => a.a), r };
  };
  const RELS = [
    rel('r1', 5, 'OP 4821', 'CAMISA 78" COM FRISOS', 'Torno CNC 3', 'Rafael Souza', 4, 1, 2185, [90, 455, 250, 690, 320, 380]),
    rel('r2', 3, 'OP 4830', 'EIXO ESCALONADO Ø80 X 600', 'Torno 5', 'Thiago Martins', 3, 1, 465, [70, 205, 85, 75, 30]),
    rel('r3', 2, 'OP 4835', 'FLANGE Ø300 COM FUROS', 'Fresadora 1', 'André Barbosa', 3, 1, 390, [50, 85, 190, 65]),
    rel('r4', 1, 'OP 4842', 'FLANGE Ø300 COM FUROS', 'Furadeira radial', 'Lucas Ferreira', 2, 0, 375, [45, 100, 170, 60]),
    rel('r5', 0, 'OP 4851', 'EIXO ESCALONADO Ø80 X 600', 'Retífica 1', 'Paulo Ribeiro', 1, 0, 410, [60, 170, 95, 55, 30])
  ];
  const RESUMO = {};
  RELS.forEach(r => { RESUMO[r.op.toLowerCase()] = { op: r.op, real_min: r.atual, maquina: r.maquina, operador: r.operador, trocadas: r.trocadas, quebradas: r.quebra }; });
  const CALCS = [
    { id: 'c1', op: 'OP 4821', t: 'f', criado: diasAtras(4) + 'T09:10:00', est: 104.3,
      campos: { inicio: '', pini: '0', pfin: '12', lfundo: '4', grau: '45', pp: '1.5', rpm: '60', avanco: '0.3', aux: '0.3', qtd: '40', feitos: '6', t1m: '' },
      rows: [['Profundidade total', '12 mm'], ['Largura na crista', '13,94 mm'], ['Passes por friso', '8'], ['Tempo de corte por friso', '0h01'], ['Tempo por friso', '0h03'], ['Frisos restantes', '34'], ['Estimativa de horas', '1h44']] },
    { id: 'c2', op: 'OP 4830', t: 'd', criado: diasAtras(3) + 'T14:25:00', est: 10,
      campos: { inicio: '', di: '85', df: '80', cp: '600', rpm: '400', av: '0.3', ap: '1.25' },
      rows: [['Material a tirar no diâmetro', '5 mm'], ['Passes até o Ø final', '2'], ['Tempo por passe', '0h05'], ['Estimativa de horas', '0h10']] }
  ];
  const opDados = op => {
    const k = (op || '').trim().toLowerCase(), x = RESUMO[k];
    if (!x) return { achou: false, crono: true, ferramentaria: true, maquina: '', operador: '', trocadas: 0, quebradas: 0, real_min: null, trab_min: null, pausa_min: null };
    return { achou: true, crono: true, ferramentaria: true, maquina: x.maquina, operador: x.operador, trocadas: x.trocadas, quebradas: x.quebradas, real_min: x.real_min, trab_min: x.real_min + 40, pausa_min: 40 };
  };

  /* ---------- "servidor" ---------- */
  const ROTAS = {
    crono: {
      '/api/dia': q => diaCrono(q.get('data') || HOJE),
      '/api/operador': q => operadorMes(q.get('nome') || '', q.get('mes') || HOJE.slice(0, 7)),
      '/api/eu': () => ({ nome: 'Demonstração' })
    },
    ferramentaria: {
      '/api/dia': q => ({ data: q.get('data') || HOJE, hoje: HOJE, agora: hms(agoraSec()), saidas: (q.get('data') || HOJE) === HOJE ? SAIDAS : [] }),
      '/api/colaboradores': () => OPER.map(o => o.nome),
      '/api/recursos': () => RECURSOS,
      '/api/colaborador': q => {
        const o = OPER.find(x => x.nome.toLowerCase() === (q.get('nome') || '').trim().toLowerCase());
        return o ? { achou: true, op: o.op2 || o.op, integracao: true } : { achou: false, op: '', integracao: true };
      },
      '/api/eu': () => ({ nome: 'Demonstração' })
    },
    relatorio: {
      '/api/info': () => ({ hoje: HOJE, agora: HOJE + 'T10:42' }),
      '/api/relatorios': () => RELS,
      '/api/pecas': () => PECAS,
      '/api/calculos': () => CALCS,
      '/api/resumo_ops': () => RESUMO,
      '/api/op_dados': q => opDados(q.get('op')),
      '/api/eu': () => ({ nome: 'Demonstração' })
    }
  }[SIS] || {};

  const json = (x, status = 200) => new Response(JSON.stringify(x), { status, headers: { 'Content-Type': 'application/json' } });
  window.fetch = async (u, opt = {}) => {
    const url = new URL(u, location.href), m = (opt.method || 'GET').toUpperCase();
    if (m !== 'GET') {
      if (url.pathname === '/api/img') return new Response('Demonstração: o envio de fotos só funciona no sistema real.', { status: 403 });
      aviso();
      return json({});
    }
    const h = ROTAS[url.pathname];
    return h ? json(h(url.searchParams)) : json({});
  };
})();
