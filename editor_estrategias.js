// Editor de estratégias: uma estratégia e uma etapa por vez, sem formulários aninhados.
const TIPOS_REGRAS = {
  RSI: { rotulo: "RSI", operadores: ["gt", "gte", "lt", "lte", "between", "sobe", "cai"] },
  SRSI_K: { rotulo: "StochRSI K", operadores: ["gt", "gte", "lt", "lte", "between", "cruza_acima", "cruza_abaixo", "acima_d"] },
  SRSI_D: { rotulo: "StochRSI D", operadores: ["gt", "gte", "lt", "lte", "between"] },
  DIVERGENCIA_RSI: { rotulo: "Divergência RSI", operadores: ["alta", "baixa"] }
};
const ROTULOS_OPERADORES = {
  gt: "Maior que", gte: "Maior ou igual a", lt: "Menor que", lte: "Menor ou igual a",
  between: "Entre", sobe: "Subindo", cai: "Caindo",
  cruza_acima: "K cruza D para cima", cruza_abaixo: "K cruza D para baixo", acima_d: "Último cruzamento para cima",
  alta: "De alta", baixa: "De baixa"
};
let estrategiasEdicao = [];
let estrategiaSelecionada = 0;
let etapaSelecionada = 0;
let avisoPonto = null;
let aoRenderizarEditor = null;

// Ajusta os limites numéricos da etapa aos valores do ponto clicado no gráfico.
function aplicarPontoNaRegra(regra, ponto, mudancas = []) {
  if (regra.tipo === "grupo") {
    regra.condicoes.forEach(filho => aplicarPontoNaRegra(filho, ponto, mudancas));
    return mudancas;
  }
  const valor = { SRSI_K: ponto.k, SRSI_D: ponto.d, RSI: ponto.rsi }[regra.tipo];
  if (regra.tempo !== ponto.tempo || !Number.isFinite(valor) || !["gt", "gte", "lt", "lte"].includes(regra.operador)) {
    return mudancas;
  }
  // Arredonda para o lado que mantém o próprio ponto dentro da condição.
  const novo = regra.operador.startsWith("l")
    ? Math.min(100, regra.operador === "lt" ? Math.floor(valor) + 1 : Math.ceil(valor))
    : Math.max(0, regra.operador === "gt" ? Math.ceil(valor) - 1 : Math.floor(valor));
  mudancas.push(`${TIPOS_REGRAS[regra.tipo].rotulo}: ${regra.valor} → ${novo}`);
  regra.valor = novo;
  return mudancas;
}

function lerPontoGrafico(parametros) {
  const data = parametros.get("data");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(data || "")) return null;
  const numero = nome => parametros.has(nome) ? Number(parametros.get(nome)) : NaN;
  return { data, tempo: parametros.get("tempo"), k: numero("k"), d: numero("d"), rsi: numero("rsi") };
}

function textoAvisoPonto(ponto, mudancas) {
  const tempos = { "1mo": "mensal", "1wk": "semanal", "1d": "diário" };
  const valores = [["StochRSI K", ponto.k], ["StochRSI D", ponto.d], ["RSI", ponto.rsi]]
    .filter(([, valor]) => Number.isFinite(valor))
    .map(([nome, valor]) => `${nome} ${valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 })}`).join(" · ");
  const origem = `Ponto de ${ponto.data.split("-").reverse().join("/")} (${tempos[ponto.tempo] || ponto.tempo}): ${valores}.`;
  return mudancas.length
    ? `${origem} Limites preenchidos: ${mudancas.join("; ")}. Revise e salve para aplicar.`
    : `${origem} Esta etapa não tem limite numérico nesse tempo gráfico para preencher.`;
}

function opcoesEstrategia(opcoes, selecionada) {
  return Object.entries(opcoes).map(([valor, rotulo]) =>
    `<option value="${escaparEstrategia(valor)}"${valor === selecionada ? " selected" : ""}>${escaparEstrategia(rotulo)}</option>`
  ).join("");
}

function campoTexto(caminho, campo, valor, rotulo, longo = false) {
  const atributos = `data-caminho="${caminho}" data-campo="${campo}" required`;
  return longo
    ? `<label class="campo">${rotulo}<textarea rows="2" ${atributos}>${escaparEstrategia(valor)}</textarea></label>`
    : `<label class="campo">${rotulo}<input type="text" ${atributos} value="${escaparEstrategia(valor)}"></label>`;
}

function campoDeslizante(caminho, campo, valor, rotulo, minimo, maximo, passo = 1) {
  const atributos = `data-caminho="${caminho}" data-campo="${campo}" min="${minimo}" max="${maximo}" step="${passo}" value="${escaparEstrategia(valor)}"`;
  return `<div class="campo">${rotulo}<div class="deslizante">
    <input type="range" ${atributos} aria-label="${rotulo}">
    <input type="number" ${atributos.replace(`step="${passo}"`, 'step="any"')} aria-label="${rotulo}" required></div></div>`;
}

function permiteValidade(regra) {
  return regra.tipo === "grupo" ? regra.condicoes.every(permiteValidade)
    : regra.tempo === "1wk" && regra.candle === "fechado";
}

function renderizarCondicao(regra, caminho) {
  const operadores = Object.fromEntries(TIPOS_REGRAS[regra.tipo].operadores.map(op => [op, ROTULOS_OPERADORES[op]]));
  const limites = regra.operador === "between"
    ? campoDeslizante(caminho, "min", regra.min, "Mínimo", 0, 100) + campoDeslizante(caminho, "max", regra.max, "Máximo", 0, 100)
    : ["gt", "gte", "lt", "lte"].includes(regra.operador)
      ? campoDeslizante(caminho, "valor", regra.valor, "Valor", 0, 100) : "";
  return `<div class="grade">
    <label class="campo">Indicador<select data-caminho="${caminho}" data-campo="tipo">${opcoesEstrategia(Object.fromEntries(Object.entries(TIPOS_REGRAS).map(([id, tipo]) => [id, tipo.rotulo])), regra.tipo)}</select></label>
    <label class="campo">Tempo gráfico<select data-caminho="${caminho}" data-campo="tempo">${opcoesEstrategia({ "1mo": "Mensal", "1wk": "Semanal", "1d": "Diário" }, regra.tempo)}</select></label>
    <label class="campo">Candle<select data-caminho="${caminho}" data-campo="candle">${opcoesEstrategia(regra.tipo === "DIVERGENCIA_RSI" ? { fechado: "Fechado" } : { atual: "Atual (em formação)", fechado: "Fechado" }, regra.candle)}</select></label>
    <label class="campo">Condição<select data-caminho="${caminho}" data-campo="operador">${opcoesEstrategia(operadores, regra.operador)}</select></label>
    ${campoDeslizante(caminho, "periodo", regra.periodo, "Período", 2, 50)}
    ${limites}
  </div>`;
}

// Grupos são exibidos como blocos planos; o recuo indica a hierarquia E/OU.
function renderizarEditorRegra(regra, caminho, profundidade = 0, remover = "") {
  const botaoRemover = remover ? `<button type="button" class="danger" ${remover}>Remover</button>` : "";
  if (regra.tipo !== "grupo") {
    return `<div class="bloco-regra">${renderizarCondicao(regra, caminho)}${botaoRemover}</div>`;
  }
  const filhos = regra.condicoes.map((filho, indice) => renderizarEditorRegra(
    filho, `${caminho}.condicoes.${indice}`, profundidade + 1,
    `data-acao-estrategia="remover-regra" data-caminho="${caminho}" data-indice="${indice}"`
  )).join("");
  return `<div class="${profundidade ? "grupo-regra" : "grupo-raiz"}">
    <div class="barra-grupo"><label>Atender
      <select data-caminho="${caminho}" data-campo="modo">${opcoesEstrategia({ e: "todas as condições (E)", ou: "qualquer condição (OU)" }, regra.modo)}</select></label>
      ${botaoRemover}</div>
    ${filhos}
    <div class="chips">
      <button type="button" class="secondary" data-acao-estrategia="adicionar-regra" data-caminho="${caminho}">+ Condição</button>
      ${profundidade < 7 ? `<button type="button" class="secondary" data-acao-estrategia="adicionar-grupo" data-caminho="${caminho}">+ Grupo E/OU</button>` : ""}
    </div></div>`;
}

function limitarSelecao() {
  estrategiaSelecionada = Math.max(0, Math.min(estrategiaSelecionada, estrategiasEdicao.length - 1));
  const etapas = estrategiasEdicao[estrategiaSelecionada]?.etapas || [];
  etapaSelecionada = Math.max(0, Math.min(etapaSelecionada, etapas.length - 1));
}

function renderizarEditorEstrategias() {
  limitarSelecao();
  const container = document.getElementById("editor-estrategias");
  const perfil = estrategiasEdicao[estrategiaSelecionada];
  aoRenderizarEditor?.(perfil);
  if (!perfil) {
    container.innerHTML = '<p class="nota">Nenhuma estratégia. Crie uma nova.</p>';
    return;
  }
  const i = estrategiaSelecionada;
  const j = etapaSelecionada;
  const seletor = estrategiasEdicao.map((item, indice) =>
    `<button type="button" class="chip${indice === i ? " ativo" : ""}" data-acao-estrategia="selecionar-estrategia" data-indice="${indice}">${item.ativa ? "🟢" : "⚪"} ${escaparEstrategia(item.nome)}</button>`
  ).join("");
  const nomeEtapa = indice => indice === perfil.etapas.length - 1 ? "🚀 Gatilho" : `${indice + 1}. Pré-requisito`;
  const abas = perfil.etapas.map((etapa, indice) =>
    `<button type="button" class="chip${indice === j ? " ativo" : ""}" data-acao-estrategia="selecionar-etapa" data-etapa="${indice}">${nomeEtapa(indice)}: ${escaparEstrategia(etapa.nome)}</button>`
  ).join("");
  const etapa = perfil.etapas[j];
  const painelEtapa = etapa ? `<section class="card">
      <h3>${nomeEtapa(j)}</h3>
      ${avisoPonto?.perfil === perfil.id && avisoPonto.etapa === j
    ? `<p class="aviso-ponto" role="status">${escaparEstrategia(avisoPonto.texto)}</p>` : ""}
      ${renderizarEditorRegra(etapa.regra, `${i}.etapas.${j}.regra`)}
      ${permiteValidade(etapa.regra)
    ? campoDeslizante(`${i}.etapas.${j}`, "validade_semanas", etapa.validade_semanas || 1, "Validade após confirmar (semanas)", 1, 52)
    : ""}
      <details><summary>Nome, explicação e exemplo</summary>
        ${campoTexto(`${i}.etapas.${j}`, "nome", etapa.nome, "Nome")}
        ${campoTexto(`${i}.etapas.${j}`, "descricao", etapa.descricao, "Explicação", true)}
        ${campoTexto(`${i}.etapas.${j}`, "exemplo", etapa.exemplo, "Exemplo", true)}
      </details>
      <button type="button" class="danger" data-acao-estrategia="remover-etapa" data-etapa="${j}">Remover etapa</button>
    </section>` : "";

  container.innerHTML = `<div class="chips">${seletor}</div>
    <section class="card">
      <label class="interruptor"><input type="checkbox" data-caminho="${i}" data-campo="ativa" ${perfil.ativa ? "checked" : ""}> Estratégia ativa</label>
      <div class="grade">
        ${campoTexto(String(i), "nome", perfil.nome, "Nome")}
        <label class="campo">Confirmação do gatilho<select data-caminho="${i}" data-campo="confirmacao_gatilho">
          ${opcoesEstrategia({ horaria: "A cada varredura horária", fechamento: "Após o fechamento diário" }, perfil.confirmacao_gatilho || "horaria")}</select></label>
      </div>
      ${campoTexto(String(i), "descricao", perfil.descricao, "Descrição", true)}
      ${campoTexto(String(i), "mensagem", perfil.mensagem, "Mensagem do alerta")}
      <button type="button" class="danger" data-acao-estrategia="remover-perfil">Excluir estratégia</button>
    </section>
    <div class="chips">${abas}
      <button type="button" class="chip" data-acao-estrategia="adicionar-etapa">+ Pré-requisito</button></div>
    ${painelEtapa}`;
}

function iniciarEditorEstrategias(config, { id, etapa, ponto } = {}) {
  estrategiasEdicao = JSON.parse(JSON.stringify(config.estrategias || []));
  const indice = estrategiasEdicao.findIndex(perfil => perfil.id === id);
  estrategiaSelecionada = indice >= 0 ? indice : 0;
  etapaSelecionada = indice >= 0 && Number.isInteger(etapa) ? etapa : 0;
  avisoPonto = null;
  const alvo = indice >= 0 ? estrategiasEdicao[indice].etapas[etapaSelecionada] : null;
  if (ponto && alvo) {
    avisoPonto = {
      perfil: id, etapa: etapaSelecionada,
      texto: textoAvisoPonto(ponto, aplicarPontoNaRegra(alvo.regra, ponto))
    };
  }
  renderizarEditorEstrategias();
}

function objetoEstrategia(caminho) {
  return caminho.split(".").reduce((obj, parte) => obj[parte], estrategiasEdicao);
}

function regraPadrao() {
  return { tipo: "RSI", periodo: 14, tempo: "1d", candle: "fechado", operador: "gte", valor: 50 };
}

function validarEditorEstrategias() {
  const validarRegra = regra => {
    if (regra.tipo === "grupo") {
      if (!regra.condicoes.length) throw new Error("Cada grupo precisa ter ao menos uma condição.");
      regra.condicoes.forEach(validarRegra);
    } else {
      if (!Number.isInteger(regra.periodo) || regra.periodo < 2 || regra.periodo > 1000)
        throw new Error("Período deve estar entre 2 e 1000.");
      if (regra.operador === "between" && (!Number.isFinite(regra.min) || !Number.isFinite(regra.max) || regra.min > regra.max))
        throw new Error("Revise os limites da condição.");
      if (["gt", "gte", "lt", "lte"].includes(regra.operador) && !Number.isFinite(regra.valor))
        throw new Error("Informe um valor para a condição.");
    }
  };
  for (const perfil of estrategiasEdicao) {
    if (!perfil.nome.trim() || !perfil.descricao.trim() || !perfil.mensagem.trim() || !perfil.etapas.length)
      throw new Error(`Preencha nome, descrição, mensagem e ao menos um gatilho em "${perfil.nome}".`);
    for (const etapa of perfil.etapas) {
      if (!etapa.nome.trim() || !etapa.descricao.trim() || !etapa.exemplo.trim())
        throw new Error(`Preencha nome, explicação e exemplo de cada etapa em "${perfil.nome}".`);
      validarRegra(etapa.regra);
      if (!(etapa.validade_semanas > 1) || !permiteValidade(etapa.regra)) delete etapa.validade_semanas;
    }
  }
}

function aplicarCampo(alvo) {
  const objeto = objetoEstrategia(alvo.dataset.caminho);
  const campo = alvo.dataset.campo;
  const numerico = ["number", "range"].includes(alvo.type) || campo === "validade_semanas";
  objeto[campo] = alvo.type === "checkbox" ? alvo.checked
    : numerico ? (alvo.value === "" ? NaN : Number(alvo.value))
    : alvo.value;
  return { objeto, campo };
}

function instalarEditorEstrategias(obterConfig, aoSalvar, selecao) {
  iniciarEditorEstrategias(obterConfig(), selecao);
  const editor = document.getElementById("editor-estrategias");
  editor.oninput = evento => {
    const alvo = evento.target;
    if (!alvo.dataset.caminho || !["number", "range", "text", "textarea"].includes(alvo.type)) return;
    aplicarCampo(alvo);
    for (const par of alvo.parentElement?.querySelectorAll?.(`[data-campo="${alvo.dataset.campo}"]`) || []) {
      if (par !== alvo) par.value = alvo.value;
    }
  };
  editor.onchange = evento => {
    const alvo = evento.target;
    if (!alvo.dataset.caminho || !alvo.dataset.campo) return;
    const { objeto, campo } = aplicarCampo(alvo);
    if (campo === "tipo") {
      objeto.operador = TIPOS_REGRAS[objeto.tipo].operadores[0];
      if (objeto.tipo === "DIVERGENCIA_RSI") objeto.candle = "fechado";
    }
    if (campo === "tipo" || campo === "operador") {
      if (objeto.operador === "between") { objeto.min = 20; objeto.max = 80; }
      if (["gt", "gte", "lt", "lte"].includes(objeto.operador)) objeto.valor = 50;
    }
    if (["tipo", "operador", "tempo", "candle", "ativa", "nome"].includes(campo)) renderizarEditorEstrategias();
  };
  editor.onclick = evento => {
    const botao = evento.target.closest("[data-acao-estrategia]");
    if (!botao) return;
    const { acaoEstrategia: acao, caminho, indice, etapa } = botao.dataset;
    const perfil = estrategiasEdicao[estrategiaSelecionada];
    if (acao === "selecionar-estrategia") {
      estrategiaSelecionada = Number(indice);
      etapaSelecionada = 0;
    } else if (acao === "selecionar-etapa") {
      etapaSelecionada = Number(etapa);
    } else if (acao === "remover-perfil") {
      if (!confirm("Excluir esta estratégia?")) return;
      estrategiasEdicao.splice(estrategiaSelecionada, 1);
      etapaSelecionada = 0;
    } else if (acao === "adicionar-etapa") {
      etapaSelecionada = Math.max(0, perfil.etapas.length - 1);
      perfil.etapas.splice(etapaSelecionada, 0, {
        nome: "Novo pré-requisito", descricao: "Descreva a condição.", exemplo: "Descreva um exemplo.",
        regra: { tipo: "grupo", modo: "e", condicoes: [regraPadrao()] }
      });
    } else if (acao === "remover-etapa") {
      perfil.etapas.splice(Number(etapa), 1);
    } else if (acao === "remover-regra") {
      objetoEstrategia(caminho).condicoes.splice(Number(indice), 1);
    } else if (acao === "adicionar-regra") {
      objetoEstrategia(caminho).condicoes.push(regraPadrao());
    } else if (acao === "adicionar-grupo") {
      objetoEstrategia(caminho).condicoes.push({ tipo: "grupo", modo: "e", condicoes: [regraPadrao()] });
    }
    renderizarEditorEstrategias();
  };
  document.getElementById("adicionar-estrategia").onclick = () => {
    let id = `estrategia_${Date.now()}`;
    while (estrategiasEdicao.some(perfil => perfil.id === id)) id += "0";
    estrategiasEdicao.push({
      id, revisao: "nova", nome: "Nova estratégia", ativa: false, descricao: "Descreva a estratégia.",
      mensagem: "Gatilho de compra ativo.", confirmacao_gatilho: "horaria",
      etapas: [{
        nome: "Gatilho", descricao: "Descreva o gatilho.", exemplo: "Descreva um exemplo.",
        regra: { tipo: "grupo", modo: "e", condicoes: [regraPadrao()] }
      }]
    });
    estrategiaSelecionada = estrategiasEdicao.length - 1;
    etapaSelecionada = 0;
    renderizarEditorEstrategias();
  };
  document.getElementById("form-estrategias").onsubmit = async evento => {
    evento.preventDefault();
    const status = document.getElementById("status-estrategias");
    try {
      validarEditorEstrategias();
      const base = obterConfig();
      const novaConfig = JSON.parse(JSON.stringify(base));
      novaConfig.estrategias = JSON.parse(JSON.stringify(estrategiasEdicao));
      for (const perfil of novaConfig.estrategias) {
        const anterior = (base.estrategias || []).find(item => item.id === perfil.id);
        if (!anterior || JSON.stringify(perfil) !== JSON.stringify(anterior)) {
          perfil.revisao = `r_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
        }
      }
      status.textContent = "Salvando...";
      const salvou = await salvarConfigGitHub({ estrategias: novaConfig.estrategias }, "Atualiza estratégias do monitor", {
        base: { estrategias: base.estrategias }, secoes: ["estrategias"]
      }, "estrategias.json");
      if (!salvou) {
        status.textContent = "Alterações não salvas.";
        return;
      }
      await aoSalvar(novaConfig);
      status.textContent = "✅ Estratégias salvas; os resultados mudam na próxima varredura.";
    } catch (erro) {
      console.error("Erro ao salvar estratégias.", erro);
      status.textContent = erro.message;
    }
  };
}
