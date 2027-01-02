// Exibição das estratégias e dos resultados calculados pelo monitor.
function escaparEstrategia(valor) {
  return String(valor ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);
}

function textoRegra(regra) {
  const nomes = { RSI: "RSI", SRSI_K: "StochRSI K", SRSI_D: "StochRSI D", DIVERGENCIA_RSI: "Divergência RSI" };
  const tempos = { "1d": "diário", "1wk": "semanal", "1mo": "mensal" };
  const operadores = {
    gt: ">", gte: "≥", lt: "<", lte: "≤", between: "entre",
    sobe: "subindo", cai: "caindo", cruza_acima: "cruza D para cima",
    cruza_abaixo: "cruza D para baixo", alta: "de alta", baixa: "de baixa"
  };
  const limite = regra.operador === "between" ? `${regra.min} e ${regra.max}`
    : ["gt", "gte", "lt", "lte"].includes(regra.operador) ? regra.valor : "";
  const valor = regra.valor_atual === null || regra.valor_atual === undefined
    ? "indisponível" : typeof regra.valor_atual === "number"
      ? regra.valor_atual.toLocaleString("pt-BR", { maximumFractionDigits: 1 })
      : regra.valor_atual;
  const nome = `${nomes[regra.tipo] || regra.tipo} ${regra.periodo} ${tempos[regra.tempo] || regra.tempo} (${regra.candle === "fechado" ? "fechado" : "atual"})`;
  if (regra.operador === "acima_d") {
    const ultimo = regra.atendida === true ? "para cima" : regra.atendida === false ? "para baixo" : "indisponível";
    return `${nome} — último cruzamento de K com D: ${ultimo}`;
  }
  return `${nome} ${operadores[regra.operador] || regra.operador} ${limite} — valor: ${valor}`;
}

// Texto da regra gerado a partir dos próprios parâmetros, para nunca ficar desatualizado.
function descreverRegra(regra, aninhado = false) {
  if (regra.tipo === "grupo") {
    const texto = regra.condicoes.map(item => descreverRegra(item, true)).join(regra.modo === "e" ? " e " : " ou ");
    return aninhado && regra.condicoes.length > 1 ? `(${texto})` : texto;
  }
  const tempo = { "1d": "diário", "1wk": "semanal", "1mo": "mensal" }[regra.tempo] || regra.tempo;
  const indicador = { RSI: "RSI", SRSI_K: "StochRSI K", SRSI_D: "StochRSI D" }[regra.tipo];
  const candle = regra.candle === "fechado" ? "candle fechado" : "candle atual";
  const numero = valor => Number(valor).toLocaleString("pt-BR", { maximumFractionDigits: 2 });
  if (regra.tipo === "DIVERGENCIA_RSI") return `Divergência de ${regra.operador} do RSI ${regra.periodo} ${tempo} (${candle})`;
  if (regra.operador === "acima_d") return `último cruzamento ${tempo} de K com D para cima (StochRSI ${regra.periodo}, ${candle})`;
  if (["cruza_acima", "cruza_abaixo"].includes(regra.operador)) {
    const direcao = regra.operador === "cruza_acima" ? "cima" : "baixo";
    return `K cruza D para ${direcao} no ${tempo} (StochRSI ${regra.periodo}, ${candle})`;
  }
  const condicao = regra.operador === "between" ? `entre ${numero(regra.min)} e ${numero(regra.max)}`
    : { sobe: "subindo", cai: "caindo" }[regra.operador]
      || `${{ gt: ">", gte: "≥", lt: "<", lte: "≤" }[regra.operador]} ${numero(regra.valor)}`;
  return `${indicador} ${regra.periodo} ${tempo} ${condicao} (${candle})`;
}

function textoValidade(regra) {
  return regra.confirmada_em
    ? ` — confirmada em ${regra.confirmada_em.split("-").reverse().join("/")}, vale ${regra.validade_semanas} semanas` : "";
}

function renderizarResultadoRegra(regra) {
  const icone = regra.atendida === true ? "✅" : regra.atendida === false ? "❌" : "⚪";
  if (regra.tipo === "grupo") {
    return `<li>${icone} ${regra.modo === "e" ? "Todas as condições" : "Qualquer condição"}${escaparEstrategia(textoValidade(regra))}<ul>${regra.condicoes.map(renderizarResultadoRegra).join("")}</ul></li>`;
  }
  return `<li>${icone} ${escaparEstrategia(textoRegra(regra))}</li>`;
}

function temposRegra(regra) {
  if (!regra) return [];
  if (regra.tipo === "grupo") return regra.condicoes.flatMap(temposRegra);
  return regra.tempo ? [regra.tempo] : [];
}

// Cada etapa depende das de tempo gráfico maior; no mesmo tempo, vale a ordem configurada.
function encadearEtapas(etapas) {
  const ordem = { "1mo": 3, "1wk": 2, "1d": 1 };
  let bloqueadaPor = null;
  return etapas.map((etapa, indice) => {
    const tempos = [...new Set(temposRegra(etapa.resultado || etapa.regra))]
      .sort((a, b) => (ordem[b] || 0) - (ordem[a] || 0));
    return { etapa, indice, tempos, prioridade: ordem[tempos[0]] || 0 };
  }).sort((a, b) => b.prioridade - a.prioridade || a.indice - b.indice).map(item => {
    const elo = { ...item, bloqueadaPor };
    const atendida = item.etapa.resultado ? item.etapa.resultado.atendida : item.etapa.atendida;
    if (atendida !== true) bloqueadaPor = bloqueadaPor || item.etapa.nome || `Etapa ${item.indice + 1}`;
    return elo;
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { encadearEtapas, lerResultadosEstrategias, descreverGatilho, descreverRegra };
}

function lerResultadosEstrategias(linha) {
  if (!linha.Resultados_Estrategias || linha.Resultados_Estrategias === "—") return [];
  const resultados = JSON.parse(linha.Resultados_Estrategias);
  if (!Array.isArray(resultados)) throw new Error("Resultados de estratégias inválidos.");
  return resultados;
}

// Situação atual do gatilho e o momento em que ele foi ativado pela última vez.
function descreverGatilho(resultado) {
  const momento = valor => typeof formatarMomento === "function" ? formatarMomento(valor) : valor;
  const ativado = resultado.ativado_em ? momento(resultado.ativado_em) : "";
  if (Array.isArray(resultado.bloqueio_agente) && resultado.bloqueio_agente.length) {
    return { classe: "estado-bloqueado", texto: "Bloqueado pelo agente" };
  }
  if (resultado.compra) {
    return { classe: "estado-compra", texto: `🟢 Ativo agora${ativado ? ` · ativado em ${ativado}` : ""}` };
  }
  const anteriores = (resultado.etapas || []).slice(0, -1);
  const preparado = anteriores.length && anteriores.every(etapa => etapa.resultado?.atendida === true);
  const estado = preparado ? "⏳ Preparado, aguardando o gatilho" : "Gatilho inativo";
  const historico = ativado && resultado.desativado_em
    ? ` · último: ativado em ${ativado} até ${momento(resultado.desativado_em)}` : "";
  return { classe: preparado ? "estado-preparado" : "nota", texto: `${estado}${historico}` };
}

function renderizarResultadosEstrategias(resultados, config) {
  const ativos = (config.estrategias || []).filter(p => p.ativa);
  if (!ativos.length) return "Sem estratégia ativa.";
  return ativos.map(perfil => {
    const resultado = resultados.find(item => perfil.id === item.id && perfil.revisao === item.revisao);
    if (!resultado) return `<p>${escaparEstrategia(perfil.nome)}: aguardando avaliação atualizada.</p>`;
    const bloqueiosAgente = Array.isArray(resultado.bloqueio_agente)
      ? resultado.bloqueio_agente : [];
    const dataFechamento = /^\d{4}-\d{2}-\d{2}$/.test(resultado.data_fechamento || "")
      ? resultado.data_fechamento.split("-").reverse().join("/") : null;
    const gatilho = descreverGatilho(resultado);
    return `<details class="resultado-estrategia">
    <summary>${bloqueiosAgente.length ? "⛔" : resultado.compra ? "🚀" : "🔎"} ${escaparEstrategia(resultado.nome)}${dataFechamento ? ` · fechamento ${dataFechamento}` : ""}
    <span class="momento ${gatilho.classe}">${escaparEstrategia(gatilho.texto)}</span></summary>
    ${bloqueiosAgente.length ? `<p><strong>Bloqueada pelo agente:</strong> ${escaparEstrategia(bloqueiosAgente.join(" "))}</p>` : ""}
    ${encadearEtapas(resultado.etapas).map(({ etapa, bloqueadaPor }, indice) => `<div class="etapa-estrategia">
      <strong>${bloqueadaPor ? "🔒" : etapa.resultado.atendida === true ? "✅" : etapa.resultado.atendida === false ? "❌" : "⚪"}
      ${escaparEstrategia(etapa.nome)}${indice === resultado.etapas.length - 1 ? " (gatilho)" : ""}${bloqueadaPor ? ` — aguarda ${escaparEstrategia(bloqueadaPor)}` : ""}</strong>
      <ul>${renderizarResultadoRegra(etapa.resultado)}</ul>
    </div>`).join("")}
  </details>`;
  }).join("");
}
