const TEMPOS_GRAFICO = [
  { tempo: "1mo", intervalo: "M", nome: "Mensal" },
  { tempo: "1wk", intervalo: "W", nome: "Semanal" },
  { tempo: "1d", intervalo: "D", nome: "Diário" }
];

function folhasRegra(regra) {
  return regra.tipo === "grupo" ? regra.condicoes.flatMap(folhasRegra) : [regra];
}

function textoCondicao(regra, tempo, aninhada = false) {
  if (regra.tipo === "grupo") {
    const texto = regra.condicoes.map(item => textoCondicao(item, tempo, regra.condicoes.length > 1))
      .join(regra.modo === "e" ? " e " : " ou ");
    return aninhada && regra.condicoes.length > 1 ? `(${texto})` : texto;
  }
  const outroTempo = regra.tempo === tempo ? ""
    : ` (${TEMPOS_GRAFICO.find(item => item.tempo === regra.tempo)?.nome.toLowerCase()})`;
  if (regra.tipo === "DIVERGENCIA_RSI") return `divergência de ${regra.operador}${outroTempo}`;
  const nome = { RSI: `RSI ${regra.periodo}`, SRSI_K: "StochRSI K", SRSI_D: "StochRSI D" }[regra.tipo] || regra.tipo;
  if (["cruza_acima", "cruza_abaixo", "cruza_acima_de_baixo"].includes(regra.operador)) {
    const nomeTempo = TEMPOS_GRAFICO.find(item => item.tempo === regra.tempo)?.nome.toLowerCase();
    const origem = regra.operador === "cruza_acima_de_baixo" ? `, vindo de baixo de ${regra.valor}` : "";
    return `${nome} cruza D para ${regra.operador === "cruza_abaixo" ? "baixo" : "cima"} no ${nomeTempo}${origem}`;
  }
  const condicao = {
    gt: `> ${regra.valor}`, gte: `≥ ${regra.valor}`, lt: `< ${regra.valor}`, lte: `≤ ${regra.valor}`,
    between: `entre ${regra.min} e ${regra.max}`, sobe: "subindo", cai: "caindo", acima_d: "com último cruzamento para cima", abaixo_d: "com último cruzamento para baixo"
  }[regra.operador] || regra.operador;
  return `${nome} ${condicao}${outroTempo}`;
}

function indicadoresGrafico(config) {
  const etapas = (config.estrategias || []).filter(perfil => perfil.ativa)
    .flatMap(perfil => perfil.etapas.map(etapa => ({ perfil, etapa, folhas: folhasRegra(etapa.regra) })));
  const folhas = etapas.flatMap(item => item.folhas);
  const periodos = tipos => [...new Set(folhas.filter(item => tipos.includes(item.tipo)).map(item => item.periodo))];
  const estocasticos = periodos(["SRSI_K", "SRSI_D"]);
  const studies = periodos(["RSI", "DIVERGENCIA_RSI"])
    .map(length => ({ id: "RSI@tv-basicstudies", inputs: { length } }));
  if (estocasticos.length) studies.push({ id: "StochasticRSI@tv-basicstudies" });
  const avisos = [];
  // O widget ignora parâmetros do StochRSI e sempre desenha 14/14/3/3.
  if (estocasticos.length && (estocasticos.some(periodo => periodo !== 14) ||
      (config.geral?.k_suavizacao ?? 3) !== 3 || (config.geral?.d_suavizacao ?? 3) !== 3)) {
    avisos.push("O StochRSI do gráfico usa 14/14/3/3 e difere dos parâmetros da estratégia.");
  }
  if (folhas.some(item => item.tipo === "DIVERGENCIA_RSI")) avisos.push("Divergências não são desenhadas.");
  if (folhas.some(item => item.candle === "fechado")) {
    avisos.push("O último candle do gráfico ainda pode estar em formação; regras de candle fechado o ignoram.");
  }
  const variasEstrategias = new Set(etapas.map(item => item.perfil)).size > 1;
  const tempos = TEMPOS_GRAFICO.filter(({ tempo }) => folhas.some(item => item.tempo === tempo))
    .map(item => ({
      ...item,
      etapas: etapas.filter(({ folhas: regras }) => regras.some(regra => regra.tempo === item.tempo))
        .map(({ perfil, etapa }) => ({
          nome: variasEstrategias ? `${perfil.nome} · ${etapa.nome}` : etapa.nome,
          condicao: textoCondicao(etapa.regra, item.tempo) +
            (etapa.validade_semanas ? `; vale por ${etapa.validade_semanas} semanas` : "")
        }))
    }));
  return { studies, tempos, avisos };
}

function iniciarGraficoAtivo({ botoes, regras, aviso, area }, config, simbolo) {
  const { studies, tempos, avisos } = indicadoresGrafico(config);
  const mostrar = selecionado => {
    for (const botao of botoes.querySelectorAll("button")) {
      botao.setAttribute("aria-pressed", String(botao.dataset.tempo === selecionado?.tempo));
    }
    regras.innerHTML = (selecionado?.etapas || []).map(etapa =>
      `<p><strong>${escaparEstrategia(etapa.nome)}:</strong> ${escaparEstrategia(etapa.condicao)}</p>`
    ).join("");
    const widget = document.createElement("div");
    widget.className = "tradingview-widget-container";
    widget.innerHTML = '<div class="tradingview-widget-container__widget"></div>';
    const script = document.createElement("script");
    script.src = "https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js";
    script.async = true;
    script.onerror = () => {
      area.textContent = "Não foi possível carregar o gráfico. Use o link acima para abri-lo no TradingView.";
    };
    script.textContent = JSON.stringify({
      autosize: true, symbol: simbolo, interval: selecionado?.intervalo || "W", timezone: "America/Sao_Paulo",
      theme: "dark", style: "1", locale: "br", allow_symbol_change: false, studies
    });
    area.replaceChildren(widget);
    widget.appendChild(script);
  };
  botoes.innerHTML = tempos.map(item =>
    `<button type="button" data-tempo="${item.tempo}">${item.nome}</button>`
  ).join("");
  botoes.onclick = evento => {
    const botao = evento.target.closest("button[data-tempo]");
    if (botao && botao.getAttribute("aria-pressed") !== "true") {
      mostrar(tempos.find(item => item.tempo === botao.dataset.tempo));
    }
  };
  aviso.textContent = avisos.join(" ");
  mostrar(tempos.find(item => item.tempo === "1wk") || tempos[0]);
}

if (typeof module !== "undefined" && module.exports) module.exports = { indicadoresGrafico };
