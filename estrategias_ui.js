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
  if (["acima_d", "abaixo_d"].includes(regra.operador)) {
    const ultimo = typeof regra.atendida !== "boolean" ? "indisponível"
      : regra.atendida === (regra.operador === "acima_d") ? "para cima" : "para baixo";
    return `${nome} — último cruzamento de K com D: ${ultimo}`;
  }
  if (regra.operador === "cruza_acima_de_baixo") {
    return `${nome} cruza D para cima vindo de baixo de ${regra.valor} — valor: ${valor}`;
  }
  return `${nome} ${operadores[regra.operador] || regra.operador} ${limite} — valor: ${valor}`;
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
    // Etapas mistas contam pelo menor tempo que usam; o maior desempata.
    return { etapa, indice, tempos, menor: ordem[tempos[tempos.length - 1]] || 0, maior: ordem[tempos[0]] || 0 };
  }).sort((a, b) => b.menor - a.menor || b.maior - a.maior || a.indice - b.indice).map(item => {
    const elo = { ...item, bloqueadaPor };
    const atendida = item.etapa.resultado ? item.etapa.resultado.atendida : item.etapa.atendida;
    if (atendida !== true) bloqueadaPor = bloqueadaPor || item.etapa.nome || `Etapa ${item.indice + 1}`;
    return elo;
  });
}

if (typeof module !== "undefined" && module.exports) module.exports = { encadearEtapas };

function lerResultadosEstrategias(linha) {
  if (!linha.Resultados_Estrategias || linha.Resultados_Estrategias === "—") return [];
  const resultados = JSON.parse(linha.Resultados_Estrategias);
  if (!Array.isArray(resultados)) throw new Error("Resultados de estratégias inválidos.");
  return resultados;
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
    return `<details class="resultado-estrategia">
    <summary>${bloqueiosAgente.length ? "⛔" : resultado.compra ? "🚀" : "🔎"} ${escaparEstrategia(resultado.nome)}${dataFechamento ? ` · fechamento ${dataFechamento}` : ""}</summary>
    ${bloqueiosAgente.length ? `<p><strong>Bloqueada pelo agente:</strong> ${escaparEstrategia(bloqueiosAgente.join(" "))}</p>` : ""}
    ${encadearEtapas(resultado.etapas).map(({ etapa, bloqueadaPor }, indice) => `<div class="etapa-estrategia">
      <strong>${bloqueadaPor ? "🔒" : etapa.resultado.atendida === true ? "✅" : etapa.resultado.atendida === false ? "❌" : "⚪"}
      ${escaparEstrategia(etapa.nome)}${indice === resultado.etapas.length - 1 ? " (gatilho)" : ""}${bloqueadaPor ? ` — aguarda ${escaparEstrategia(bloqueadaPor)}` : ""}</strong>
      <p>${escaparEstrategia(etapa.descricao)} Exemplo: ${escaparEstrategia(etapa.exemplo)}</p>
      <ul>${renderizarResultadoRegra(etapa.resultado)}</ul>
    </div>`).join("")}
  </details>`;
  }).join("");
}

const TIPOS_REGRAS = {
  RSI: { rotulo: "RSI", operadores: ["gt", "gte", "lt", "lte", "between", "sobe", "cai"] },
  SRSI_K: { rotulo: "StochRSI K", operadores: ["gt", "gte", "lt", "lte", "between", "cruza_acima", "cruza_abaixo", "cruza_acima_de_baixo", "acima_d", "abaixo_d"] },
  SRSI_D: { rotulo: "StochRSI D", operadores: ["gt", "gte", "lt", "lte", "between"] },
  DIVERGENCIA_RSI: { rotulo: "Divergência RSI", operadores: ["alta", "baixa"] }
};
const ROTULOS_OPERADORES = {
  gt: "Maior que", gte: "Maior ou igual a", lt: "Menor que", lte: "Menor ou igual a",
  between: "Entre", sobe: "Subindo", cai: "Caindo",
  cruza_acima: "K cruza D para cima", cruza_abaixo: "K cruza D para baixo",     acima_d: "Último cruzamento para cima", abaixo_d: "Último cruzamento para baixo",
  cruza_acima_de_baixo: "K cruza D para cima vindo de baixo de",
  alta: "De alta", baixa: "De baixa"
};
let estrategiasEdicao = [];

function opcoesEstrategia(opcoes, selecionada) {
  return Object.entries(opcoes).map(([valor, rotulo]) =>
    `<option value="${escaparEstrategia(valor)}"${valor === selecionada ? " selected" : ""}>${escaparEstrategia(rotulo)}</option>`
  ).join("");
}

function campoEstrategia(caminho, campo, valor, rotulo, tipo = "text") {
  return `<label>${rotulo}<input type="${tipo}" data-caminho="${caminho}" data-campo="${campo}"
    value="${escaparEstrategia(valor)}" ${tipo === "number" ? 'step="any"' : ""} required></label>`;
}

function renderizarEditorRegra(regra, caminho, profundidade = 0) {
  if (regra.tipo === "grupo") {
    return `<fieldset><legend>Grupo de condições</legend>
      <label>Combinação<select data-caminho="${caminho}" data-campo="modo">
        ${opcoesEstrategia({ e: "Todas (E)", ou: "Qualquer uma (OU)" }, regra.modo)}</select></label>
      ${regra.condicoes.map((filho, indice) => `<div class="regra-filho">
        ${renderizarEditorRegra(filho, `${caminho}.condicoes.${indice}`, profundidade + 1)}
        <button type="button" class="secondary" data-acao-estrategia="remover-regra"
          data-caminho="${caminho}" data-indice="${indice}">Remover condição</button>
      </div>`).join("")}
      <button type="button" class="secondary" data-acao-estrategia="adicionar-regra" data-caminho="${caminho}">+ Condição</button>
      ${profundidade < 7 ? `<button type="button" class="secondary" data-acao-estrategia="adicionar-grupo" data-caminho="${caminho}">+ Grupo E/OU</button>` : ""}
    </fieldset>`;
  }
  const operadores = Object.fromEntries(TIPOS_REGRAS[regra.tipo].operadores.map(op => [op, ROTULOS_OPERADORES[op]]));
  const limites = regra.operador === "between"
    ? campoEstrategia(caminho, "min", regra.min, "Mínimo", "number") + campoEstrategia(caminho, "max", regra.max, "Máximo", "number")
    : ["gt", "gte", "lt", "lte", "cruza_acima_de_baixo"].includes(regra.operador)
      ? campoEstrategia(caminho, "valor", regra.valor, "Valor", "number") : "";
  return `<div class="campos-regra-estrategia">
    <label>Indicador<select data-caminho="${caminho}" data-campo="tipo">${opcoesEstrategia(Object.fromEntries(Object.entries(TIPOS_REGRAS).map(([id, tipo]) => [id, tipo.rotulo])), regra.tipo)}</select></label>
    ${campoEstrategia(caminho, "periodo", regra.periodo, "Período", "number")}
    <label>Tempo<select data-caminho="${caminho}" data-campo="tempo">${opcoesEstrategia({ "1d": "Diário", "1wk": "Semanal", "1mo": "Mensal" }, regra.tempo)}</select></label>
    <label>Candle<select data-caminho="${caminho}" data-campo="candle">${opcoesEstrategia(regra.tipo === "DIVERGENCIA_RSI" ? { fechado: "Fechado" } : { atual: "Atual", fechado: "Fechado" }, regra.candle)}</select></label>
    <label>Condição<select data-caminho="${caminho}" data-campo="operador">${opcoesEstrategia(operadores, regra.operador)}</select></label>${limites}
  </div>`;
}

function permiteValidade(regra) {
  return regra.tipo === "grupo" ? regra.condicoes.every(permiteValidade)
    : regra.tempo === "1wk" && regra.candle === "fechado";
}

function renderizarEditorEstrategias() {
  const container = document.getElementById("editor-estrategias");
  container.innerHTML = estrategiasEdicao.map((perfil, i) => `<fieldset class="perfil-estrategia">
    <legend>${escaparEstrategia(perfil.nome)}</legend>
    <label><input type="checkbox" data-caminho="${i}" data-campo="ativa" ${perfil.ativa ? "checked" : ""}> Estratégia ativa</label>
    ${campoEstrategia(String(i), "nome", perfil.nome, "Nome")}
    ${campoEstrategia(String(i), "descricao", perfil.descricao, "Descrição")}
    ${campoEstrategia(String(i), "mensagem", perfil.mensagem, "Mensagem do alerta")}
    <label>Confirmação do gatilho<select data-caminho="${i}" data-campo="confirmacao_gatilho">
      ${opcoesEstrategia({ horaria: "A cada varredura horária", fechamento: "Após o fechamento diário" }, perfil.confirmacao_gatilho || "horaria")}</select></label>
    ${perfil.etapas.map((etapa, j) => `<fieldset><legend>${j === perfil.etapas.length - 1 ? "Gatilho final" : `Pré-requisito ${j + 1}`}</legend>
      ${campoEstrategia(`${i}.etapas.${j}`, "nome", etapa.nome, "Nome")}
      ${campoEstrategia(`${i}.etapas.${j}`, "descricao", etapa.descricao, "Explicação")}
      ${campoEstrategia(`${i}.etapas.${j}`, "exemplo", etapa.exemplo, "Exemplo")}
      ${renderizarEditorRegra(etapa.regra, `${i}.etapas.${j}.regra`)}
      ${permiteValidade(etapa.regra) ? `<label>Validade após confirmar<select data-caminho="${i}.etapas.${j}" data-campo="validade_semanas">
        ${opcoesEstrategia(Object.fromEntries([...new Set([1, 2, 3, 4, 6, 8, etapa.validade_semanas || 1])]
          .map(n => [n, n === 1 ? "Só na própria semana" : `${n} semanas`])), String(etapa.validade_semanas || 1))}</select></label>` : ""}
      <button type="button" class="secondary" data-acao-estrategia="remover-etapa" data-indice="${i}" data-etapa="${j}">Remover etapa</button>
    </fieldset>`).join("")}
    <button type="button" class="secondary" data-acao-estrategia="adicionar-etapa" data-indice="${i}">+ Pré-requisito antes do gatilho</button>
    <button type="button" class="secondary" data-acao-estrategia="remover-perfil" data-indice="${i}">Excluir estratégia</button>
  </fieldset>`).join("");
}

function iniciarEditorEstrategias(config) {
  estrategiasEdicao = JSON.parse(JSON.stringify(config.estrategias || []));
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
      if (["gt", "gte", "lt", "lte", "cruza_acima_de_baixo"].includes(regra.operador) && !Number.isFinite(regra.valor))
        throw new Error("Informe um valor para a condição.");
    }
  };
  for (const perfil of estrategiasEdicao) {
    if (!perfil.nome.trim() || !perfil.descricao.trim() || !perfil.mensagem.trim() || !perfil.etapas.length)
      throw new Error("Preencha nome, descrição, mensagem e ao menos um gatilho para cada estratégia.");
    for (const etapa of perfil.etapas) {
      if (!etapa.nome.trim() || !etapa.descricao.trim() || !etapa.exemplo.trim())
        throw new Error("Preencha nome, explicação e exemplo de cada etapa.");
      validarRegra(etapa.regra);
      if (!(etapa.validade_semanas > 1) || !permiteValidade(etapa.regra)) delete etapa.validade_semanas;
    }
  }
}

function instalarEditorEstrategias(config) {
      iniciarEditorEstrategias(config);
      const editor = document.getElementById("editor-estrategias");
      editor.onchange = evento => {
        const alvo = evento.target;
        if (!alvo.dataset.caminho || !alvo.dataset.campo) return;
        const objeto = objetoEstrategia(alvo.dataset.caminho);
        const campo = alvo.dataset.campo;
        objeto[campo] = alvo.type === "checkbox" ? alvo.checked
          : alvo.type === "number" ? (alvo.value === "" ? NaN : Number(alvo.value))
          : campo === "validade_semanas" ? Number(alvo.value)
          : alvo.value;
        if (campo === "tipo") {
          objeto.operador = TIPOS_REGRAS[objeto.tipo].operadores[0];
          if (objeto.tipo === "DIVERGENCIA_RSI") objeto.candle = "fechado";
        }
        if (campo === "tipo" || campo === "operador") {
          if (objeto.operador === "between") { objeto.min = 0; objeto.max = 100; }
          if (["gt", "gte", "lt", "lte"].includes(objeto.operador)) objeto.valor = 0;
          if (objeto.operador === "cruza_acima_de_baixo") objeto.valor = 20;
          renderizarEditorEstrategias();
        }
      };
      editor.onclick = evento => {
        const botao = evento.target.closest("[data-acao-estrategia]");
        if (!botao) return;
        const { acaoEstrategia: acao, caminho, indice, etapa } = botao.dataset;
        if (acao === "remover-perfil") {
          if (!confirm("Excluir esta estratégia?")) return;
          estrategiasEdicao.splice(Number(indice), 1);
        } else if (acao === "adicionar-etapa") {
          const etapas = estrategiasEdicao[Number(indice)].etapas;
          etapas.splice(Math.max(0, etapas.length - 1), 0, {
            nome: "Novo pré-requisito", descricao: "Descreva a condição.", exemplo: "Descreva um exemplo.",
            regra: { tipo: "grupo", modo: "e", condicoes: [regraPadrao()] }
          });
        } else if (acao === "remover-etapa") {
          estrategiasEdicao[Number(indice)].etapas.splice(Number(etapa), 1);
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
        renderizarEditorEstrategias();
      };
      document.getElementById("form-estrategias").onsubmit = async evento => {
        evento.preventDefault();
        const status = document.getElementById("status-estrategias");
        try {
          validarEditorEstrategias();
          const novaConfig = JSON.parse(JSON.stringify(configAtualRadar));
          novaConfig.estrategias = JSON.parse(JSON.stringify(estrategiasEdicao));
          for (const perfil of novaConfig.estrategias) {
            const anterior = (configAtualRadar.estrategias || []).find(item => item.id === perfil.id);
            if (!anterior || JSON.stringify(perfil) !== JSON.stringify(anterior)) {
              perfil.revisao = `r_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;
            }
          }
          status.textContent = "Salvando...";
          if (!await salvarConfigGitHub(novaConfig, "Atualiza estratégias do monitor", {
            base: configAtualRadar, secoes: ["estrategias"]
          })) {
            status.textContent = "Alterações não salvas.";
            return;
          }
          await iniciarRadar();
          status.textContent = "Estratégias salvas; aguardando próxima varredura.";
        } catch (erro) {
          console.error("Erro ao salvar estratégias.", erro);
          status.textContent = erro.message;
        }
      };
    }

    function renderizarEstrategiasAtivas(config) {
      const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
      document.getElementById("estrategias-ativas").innerHTML = perfis.length
        ? perfis.map(perfil => `<article class="card"><strong>${escaparEstrategia(perfil.nome)}</strong>
            <p>${escaparEstrategia(perfil.descricao)}</p>
            <ol>${encadearEtapas(perfil.etapas).map(({ etapa }, i) => `<li title="${escaparEstrategia(etapa.exemplo)}">
              ${escaparEstrategia(etapa.nome)}${i === perfil.etapas.length - 1 ? " (gatilho)" : ""}: ${escaparEstrategia(etapa.descricao)}
            </li>`).join("")}</ol></article>`).join("")
        : "<p>Nenhuma estratégia ativa; os ativos filtrados continuam visíveis, sem alertas.</p>";
    }
