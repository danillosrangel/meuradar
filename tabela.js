// Tabelas do painel: colunas configuráveis, ordenação, status das estratégias e legenda.
const CHAVE_PREFERENCIAS_TABELAS = "meuradar:filtros-painel:v1";
let configAtualRadar = null;

function carregarPreferenciasTabelas() {
  try {
    const preferencias = JSON.parse(localStorage.getItem(CHAVE_PREFERENCIAS_TABELAS) || "{}");
    if (preferencias && typeof preferencias === "object" && !Array.isArray(preferencias)) {
      return preferencias;
    }
    console.error("As preferências salvas das tabelas têm um formato inválido.");
  } catch (erro) {
    console.error("Não foi possível ler as preferências salvas das tabelas.", erro);
  }
  return {};
}

const preferenciasTabelas = carregarPreferenciasTabelas();

function salvarPreferenciasTabelas() {
  try {
    localStorage.setItem(CHAVE_PREFERENCIAS_TABELAS, JSON.stringify(preferenciasTabelas));
  } catch (erro) {
    console.error("Não foi possível salvar as preferências das tabelas.", erro);
  }
}

function obterPreferenciasTabela(classeId) {
  let preferencias = preferenciasTabelas[classeId];
  if (!preferencias || typeof preferencias !== "object" || Array.isArray(preferencias)) {
    preferencias = { ordenacao: null };
    preferenciasTabelas[classeId] = preferencias;
  }
  delete preferencias.filtros;
  return preferencias;
}

// Colunas que o usuário pode ligar e desligar, com o padrão definido pelo perfil de filtros.
function obterColunasOpcionais(config, classeId) {
  const classe = obterConfiguracaoClasse(config, classeId);
  const prontos = Object.entries(classe.indicadores_prontos)
    .filter(([id]) => !["Ativo", "Status", "Liquidez"].includes(id))
    .map(([id, estado]) => ({ id, padrao: estado.exibir !== false }));
  const fixas = obterColunasFixas(classe.fonte);
  return [
    { id: "Liquidez", padrao: classe.indicadores_prontos.Liquidez?.exibir !== false },
    { id: "Valor_Total", padrao: true },
    ...prontos,
    ...classe.indicadores_criados.map(item => ({ id: item.id, padrao: item.exibir !== false }))
  ].filter(coluna => !fixas.includes(coluna.id));
}

function colunaVisivel(classeId, coluna) {
  return obterPreferenciasTabela(classeId).colunas?.[coluna.id] ?? coluna.padrao;
}

function obterColunasTabela(config, classeId) {
  const visiveis = obterColunasOpcionais(config, classeId)
    .filter(coluna => colunaVisivel(classeId, coluna))
    .map(coluna => coluna.id);
  return ["Ativo", ...obterColunasFixas(config.classes[classeId].fonte), ...visiveis, "Status"];
}

function alternarColuna(config, classeId, colunaId, visivel) {
  const preferencias = obterPreferenciasTabela(classeId);
  const coluna = obterColunasOpcionais(config, classeId).find(item => item.id === colunaId);
  if (!coluna) return;
  const colunas = { ...preferencias.colunas };
  if (visivel === coluna.padrao) delete colunas[colunaId];
  else colunas[colunaId] = visivel;
  preferencias.colunas = colunas;
  salvarPreferenciasTabelas();
}

function obterNumeroDaCelula(coluna, valor, config) {
  if (coluna === "Valor_Total") {
    const numero = Number(valor);
    return Number.isFinite(numero) && numero > 0 ? numero : null;
  }
  const numerico = Boolean(obterDefinicaoIndicador(config, "prontos", coluna).operadores?.length) ||
    Boolean(config.sinais_entrada?.colunas?.[coluna]?.numerico) ||
    /^(ema|rsi|srsi)_\d+$/i.test(coluna);
  if (!numerico) return null;
  const correspondencia = String(valor || "").match(/[+-]?\d[\d,]*(?:\.\d+)?/);
  if (!correspondencia) return null;
  const numero = Number(correspondencia[0].replace(/,/g, ""));
  return Number.isFinite(numero) ? numero : null;
}

function valorOrdenacao(linha, coluna, config, classeId) {
  if (coluna === "Impostos") return obterImpostoEtf(config, linha.Ativo);
  if (coluna === "Liquidez" && !obterLiquidezExibicao(linha, config, classeId).disponivel) return "—";
  return linha[coluna] || "—";
}

function ordenarLinhas(linhas, classeId, colunas, config) {
  const ordenacao = obterPreferenciasTabela(classeId).ordenacao;
  if (!ordenacao || !colunas.includes(ordenacao.coluna)) return linhas;
  if (!["asc", "desc"].includes(ordenacao.direcao)) return linhas;

  return linhas
    .map((linha, indice) => ({ linha, indice }))
    .sort((a, b) => {
      const valorA = valorOrdenacao(a.linha, ordenacao.coluna, config, classeId);
      const valorB = valorOrdenacao(b.linha, ordenacao.coluna, config, classeId);
      const numeroA = obterNumeroDaCelula(ordenacao.coluna, valorA, config);
      const numeroB = obterNumeroDaCelula(ordenacao.coluna, valorB, config);
      if (numeroA === null && numeroB !== null) return 1;
      if (numeroB === null && numeroA !== null) return -1;

      const comparacao = numeroA !== null && numeroB !== null
        ? numeroA - numeroB
        : String(valorA).localeCompare(String(valorB), "pt-BR", { numeric: true, sensitivity: "base" });
      if (comparacao === 0) return a.indice - b.indice;
      return ordenacao.direcao === "asc" ? comparacao : -comparacao;
    })
    .map(item => item.linha);
}

function regraUsaPredicado(regra, predicado) {
  return regra.tipo === "grupo"
    ? regra.condicoes.some(filho => regraUsaPredicado(filho, predicado))
    : predicado(regra);
}

function estrategiasUsam(config, predicado) {
  return (config.estrategias || []).some(perfil =>
    perfil.ativa && perfil.etapas.some(etapa => regraUsaPredicado(etapa.regra, predicado)));
}

function renderizarCelulaStatus(linha, config) {
  const status = linha.Status && linha.Status !== "—" ? linha.Status : "";
  const desatualizado = linha.Teste_Em
    ? `<p class="nota">🧪 Atualizado pelo seu teste em ${escaparHtml(new Date(linha.Teste_Em).toLocaleString("pt-BR"))}.</p>`
    : status === "Dados desatualizados"
      ? '<p class="estado-bloqueado">⚠️ Dados desatualizados: situação da última varredura válida.</p>' : "";
  if (!linha.Resultados_Estrategias || linha.Resultados_Estrategias === "—") {
    return `<td>${desatualizado || "Aguardando varredura das estratégias."}</td>`;
  }
  try {
    return `<td>${desatualizado}${renderizarResultadosEstrategias(lerResultadosEstrategias(linha), config)}</td>`;
  } catch (erro) {
    console.error(`Resultados de estratégia inválidos para ${linha.Ativo}.`, erro);
    return "<td>Resultado indisponível; aguarde a próxima varredura.</td>";
  }
}

function condicoesDoIndicador(linha, indicador, config) {
  const condicoes = [];
  const mensagens = config.sinais_entrada.mensagens;
  const internas = String(linha.Condicoes_Indicadores || "").split(";").map(item => item.split(":"));
  const mesmoIndicador = regra => regra.periodo === indicador.periodo && regra.tempo === indicador.timeframe;

  if (indicador.tipo === "RSI" &&
      indicador.periodo === config.geral.rsi_periodo &&
      ["1wk", "1d"].includes(indicador.timeframe) &&
      estrategiasUsam(config, regra => mesmoIndicador(regra) && regra.tipo === "DIVERGENCIA_RSI")) {
    const alta = linha[indicador.timeframe === "1wk" ? "Divergencia_Sem" : "Divergencia_Dia"];
    const baixa = internas.find(([id]) => id === `div_${indicador.timeframe}`)?.[1];
    for (const [tipoDivergencia, direcao, icone] of [[alta, "alta", "🔀⬆️"], [baixa, "baixa", "🔀⬇️"]]) {
      if (!["Clássica", "Oculta"].includes(tipoDivergencia)) continue;
      const tipo = gerarSlug(tipoDivergencia);
      const ajuda = formatarModeloMensagem(mensagens.divergencia, {
        tipo: tipoDivergencia, direcao, explicacao: mensagens.divergencias[`${direcao}_${tipo}`]
      });
      condicoes.push({ texto: `${icone} ${tipoDivergencia}`, ajuda });
    }
  }

  if (indicador.tipo === "SRSI" &&
      estrategiasUsam(config, regra => mesmoIndicador(regra) && regra.tipo === "SRSI_K" &&
        ["cruza_acima", "cruza_abaixo"].includes(regra.operador))) {
    const cruzamento = internas.find(([id]) => id === indicador.id)?.[1];
    const evento = /^(alta|baixa)(?:@(\d+))?$/.exec(cruzamento || "");
    if (evento) {
      const distancia = Number(evento[2] || 0);
      const quando = distancia === 0 ? mensagens.cruzamento_agora :
        formatarModeloMensagem(mensagens.cruzamento_passado, {
          quantidade: distancia, unidade: distancia === 1 ? "candle" : "candles"
        });
      const icone = evento[1] === "alta" ? "🟢⬆️" : "🔴⬇️";
      condicoes.push({
        texto: `${icone} ${distancia === 0 ? "atual" : `${distancia}c`}`,
        ajuda: formatarModeloMensagem(mensagens.cruzamento, {
          direcao: evento[1], quando, explicacao: mensagens.cruzamentos[evento[1]],
          tempo: { "1d": "diário", "1wk": "semanal", "1mo": "mensal" }[indicador.timeframe]
        })
      });
    } else if (cruzamento === "sem_cruzamento") {
      condicoes.push({ texto: "◌", ajuda: mensagens.cruzamentos.sem_cruzamento });
    }
  }
  return condicoes;
}

function comAjuda(conteudo, ajuda, classe = "") {
  const texto = escaparHtml(ajuda);
  return `<span class="${classe ? `${classe} ` : ""}indicador-tooltip" tabindex="0" title="${texto}" aria-label="${texto}">${conteudo}</span>`;
}

function renderizarCelulaTabela(linha, coluna, config, classeId) {
  const valor = linha[coluna] || "—";
  if (coluna === "Status") return renderizarCelulaStatus(linha, config);
  if (coluna === "Impostos") return `<td>${escaparHtml(obterImpostoEtf(config, linha.Ativo))}</td>`;
  if (coluna === "Liquidez") {
    const liquidez = obterLiquidezExibicao(linha, config, classeId);
    return `<td><span title="${escaparHtml(liquidez.descricao)}">${escaparHtml(liquidez.texto)}</span></td>`;
  }
  if (coluna === "Valor_Total") {
    const tamanho = obterValorTotalExibicao(linha, config, classeId);
    return `<td><span title="${escaparHtml(tamanho.descricao)}">${escaparHtml(tamanho.texto)}</span></td>`;
  }
  if (coluna === "Ativo") {
    return valor === "—" ? "<td>—</td>" : `<td><a href="${escaparHtml(urlAtivo(linha))}">${escaparHtml(valor)}</a></td>`;
  }

  const classe = obterConfiguracaoClasse(config, classeId);
  const indicador = classe.indicadores_criados.find(item => item.id === coluna);
  const unidade = indicador ? "" : obterUnidadeIndicador(config, classe, coluna, "prontos");
  const valorHtml = escaparHtml(formatarValorIndicador(valor, unidade));
  const familia = indicador?.tipo || (/^(SRSI|RSI)_/.exec(coluna) || [])[1];
  if (!["RSI", "SRSI"].includes(familia) || valor === "—") return `<td>${valorHtml}</td>`;

  const numero = Number(String(valor).replace(",", "."));
  const faixa = Number.isFinite(numero)
    ? (config.sinais_entrada?.visualizacao_indicadores?.[familia] || [])
      .find(item => numero <= Number(item.maximo))
    : null;
  const principal = faixa
    ? comAjuda(`${escaparHtml(faixa.icone)} ${valorHtml}`,
      formatarModeloMensagem(config.sinais_entrada.mensagens.faixa_indicador, { ...faixa, valor: formatarValorIndicador(valor) }))
    : valorHtml;
  const sufixo = indicador
    ? condicoesDoIndicador(linha, indicador, config)
      .map(item => comAjuda(escaparHtml(item.texto), item.ajuda, "condicao-indicador")).join(" ")
    : "";
  return `<td>${principal}${sufixo ? ` (${sufixo})` : ""}</td>`;
}

function urlAtivo(linha) {
  return `ativo.html?${new URLSearchParams({ classe: linha.Classe, ativo: linha.Ativo })}`;
}

function normalizarLinhasPainel(ativos) {
  return ativos.map(({ Valuation = "", ...linha }) => {
    const extrair = expressao => String(Valuation || "").match(expressao)?.[1] || "—";
    const preencher = (atual, expressao) => atual && atual !== "—" ? atual : extrair(expressao);
    return {
      ...linha,
      PL: preencher(linha.PL, /P\/L:\s*([+-]?\d+(?:[.,]\d+)?)/i),
      PVP: preencher(linha.PVP, /P\/VP:\s*([+-]?\d+(?:[.,]\d+)?)/i),
      Vacancia: preencher(linha.Vacancia, /Vac:\s*([+-]?\d+(?:[.,]\d+)?%?)/i)
    };
  });
}

function renderizarLinhasTabela(linhas, colunas, config, classeId) {
  return linhas.map(linha => `<tr data-ativo-url="${escaparHtml(urlAtivo(linha))}">${colunas.map(coluna =>
    renderizarCelulaTabela(linha, coluna, config, classeId)).join("")}</tr>`).join("");
}

function renderizarSeletorColunas(config, classeId, aberto) {
  const opcoes = obterColunasOpcionais(config, classeId).map(coluna => {
    const rotulo = obterMetadadosIndicador(config, classeId, coluna.id, true).rotulo;
    return `<label><input type="checkbox" data-coluna-classe="${escaparHtml(classeId)}" data-coluna="${escaparHtml(coluna.id)}"${colunaVisivel(classeId, coluna) ? " checked" : ""}> ${escaparHtml(rotulo)}</label>`;
  }).join("");
  return `<details class="seletor-colunas"${aberto ? " open" : ""}><summary>👁️ Colunas</summary><div>${opcoes}</div></details>`;
}

function renderizarSecaoClasse(config, classeId, classe, linhasPainel, colunasAbertas) {
  const linhas = linhasPainel.filter(linha => linha.Classe === classeId);
  const colunas = obterColunasTabela(config, classeId);
  const perfil = config.perfis_filtros[classe.perfil_filtro];
  const ranking = (classe.ranking || []).map(item =>
    `${obterMetadadosIndicador(config, classeId, item.indicador).rotulo} ${item.direcao === "asc" ? "↑" : "↓"}`).join(" · ");
  const fonte = config.fontes_dados[classe.fonte] || {};
  const juros = config.macro?.decisao_juros?.[classeId];
  const linkFiltros = indicador => `filtros.html?${new URLSearchParams({ classe: classeId, ...(indicador ? { indicador } : {}) })}`;
  const regras = listarRegrasVigentes(config, classeId).map(regra =>
    `<a class="chip" href="${escaparHtml(linkFiltros(regra.id))}" title="${escaparHtml(`Editar: ${regra.descricao}`)}"><strong>${escaparHtml(regra.rotulo)}:</strong> ${escaparHtml(regra.texto)} ✏️</a>`).join("");
  const tabela = linhas.length
    ? `<div class="table-tools"><span>${linhas.length} ativos</span>${renderizarSeletorColunas(config, classeId, colunasAbertas)}
        <button class="secondary" type="button" data-clear-order="${escaparHtml(classeId)}">Limpar ordenação</button></div>
      <div class="table-scroll"><table><thead><tr>${colunas.map(coluna => {
        const meta = obterMetadadosIndicador(config, classeId, coluna, true);
        return `<th><button class="sort-button" type="button" title="${escaparHtml(obterAjudaIndicador(meta))}" data-sort-table="${escaparHtml(classeId)}" data-sort-column="${escaparHtml(coluna)}">${escaparHtml(meta.rotulo || coluna)} ↕</button></th>`;
      }).join("")}</tr></thead><tbody data-table-body="${escaparHtml(classeId)}">
        ${renderizarLinhasTabela(ordenarLinhas(linhas, classeId, colunas, config), colunas, config, classeId)}
      </tbody></table></div>`
    : '<div class="empty-msg">Nenhum ativo aprovado ou aguardando nova varredura desta classe.</div>';
  return `<div class="section" data-table-class="${escaparHtml(classeId)}">
    <div class="section-header">
      <div class="barra"><h2>${escaparHtml(classe.nome || classeId)}</h2>
        <span class="nota">${escaparHtml(fonte.rotulo || classe.fonte || "")} · ${escaparHtml(classe.estrategia || "")}</span></div>
      <div class="filter-highlight"><strong>🔎 Regras vigentes</strong>
        <div class="nota">Perfil: <a href="${escaparHtml(linkFiltros())}">${escaparHtml(perfil?.nome || classe.perfil_filtro || "—")}</a>${ranking ? ` · Ordenação: ${escaparHtml(ranking)}` : ""}</div>
        <div class="chips">${regras || `<a class="chip" href="${escaparHtml(linkFiltros())}">Nenhum filtro ativo — configurar ✏️</a>`}</div>
        ${classe.observacao ? `<div class="nota">${escaparHtml(classe.observacao)}</div>` : ""}
      </div>
      ${juros ? `<div class="meta-line">🏦 <strong>Comprar no ciclo de juros atual?</strong> <span class="${juros.startsWith("SIM") ? "estado-compra" : "estado-preparado"}">${escaparHtml(juros)}</span></div>` : ""}
      ${classe.impostos && classe.fonte !== "etf_b3" ? `<div class="meta-line">🧾 <strong>Impostos:</strong> ${escaparHtml(classe.impostos)}</div>` : ""}
    </div><div class="table-wrap">${tabela}</div>
  </div>`;
}

function renderizarTabelas(config, ativos, colunasAbertas = "") {
  const container = document.getElementById("tabelas-container");
  const linhasPainel = normalizarLinhasPainel(ativos);
  container.innerHTML = Object.entries(config.classes).map(([classeId, classe]) => {
    try {
      return renderizarSecaoClasse(config, classeId, classe, linhasPainel, classeId === colunasAbertas);
    } catch (erro) {
      console.error(`Falha ao exibir a classe ${classeId}.`, erro);
      return `<div class="section card">⚠️ Não foi possível exibir ${escaparHtml(classe.nome || classeId)}: ${escaparHtml(erro.message)}</div>`;
    }
  }).join("");

  container.onchange = evento => {
    const alvo = evento.target;
    if (!alvo.dataset?.coluna) return;
    alternarColuna(config, alvo.dataset.colunaClasse, alvo.dataset.coluna, alvo.checked);
    renderizarTabelas(config, ativos, alvo.dataset.colunaClasse);
  };

  container.onclick = evento => {
    const alvo = evento.target instanceof Element ? evento.target : null;
    if (!alvo) return;
    const linha = alvo.closest("tr[data-ativo-url]");
    if (linha && !alvo.closest("a, button, details, summary")) {
      window.location.href = linha.dataset.ativoUrl;
      return;
    }
    const classeId = alvo.closest("[data-sort-table]")?.dataset.sortTable ||
      alvo.closest("[data-clear-order]")?.dataset.clearOrder;
    if (!classeId) return;
    const preferencias = obterPreferenciasTabela(classeId);
    if (alvo.closest("[data-clear-order]")) preferencias.ordenacao = null;
    else {
      const coluna = alvo.closest("[data-sort-table]").dataset.sortColumn;
      if (!preferencias.ordenacao || preferencias.ordenacao.coluna !== coluna) {
        preferencias.ordenacao = { coluna, direcao: "asc" };
      } else {
        preferencias.ordenacao.direcao = preferencias.ordenacao.direcao === "asc" ? "desc" : "asc";
      }
    }
    salvarPreferenciasTabelas();
    const corpo = container.querySelector(`[data-table-body="${classeId}"]`);
    if (!corpo) return;
    const colunas = obterColunasTabela(config, classeId);
    corpo.innerHTML = renderizarLinhasTabela(ordenarLinhas(
      linhasPainel.filter(item => item.Classe === classeId), classeId, colunas, config
    ), colunas, config, classeId);
  };
}

const TEMPOS_LEGENDA = { "1mo": "mensal", "1wk": "semanal", "1d": "diário" };

function renderizarLegenda(config) {
  const ativas = (config.estrategias || []).filter(perfil => perfil.ativa);
  if (!ativas.length) {
    return '<p>Nenhuma estratégia ativa: os ativos filtrados continuam visíveis, sem alertas. <a href="estrategia.html">Configurar estratégias</a></p>';
  }
  const usos = new Map();
  const coletar = regra => {
    if (regra.tipo === "grupo") return regra.condicoes.forEach(coletar);
    if (!usos.has(regra.tipo)) usos.set(regra.tipo, new Set());
    usos.get(regra.tipo).add(regra.tempo);
    if (["cruza_acima", "cruza_abaixo", "acima_d"].includes(regra.operador)) usos.set("CRUZAMENTO", true);
  };
  ativas.forEach(perfil => perfil.etapas.forEach(etapa => coletar(etapa.regra)));

  const estrategias = ativas.map(perfil => `<div class="card legenda-estrategia">
    <a href="estrategia.html?id=${encodeURIComponent(perfil.id)}"><strong>${escaparHtml(perfil.nome)}</strong></a>
    <ol>${encadearEtapas(perfil.etapas).map(({ etapa }, i) =>
      `<li title="${escaparHtml(descreverRegra(etapa.regra))}">${escaparHtml(etapa.nome)}${i === perfil.etapas.length - 1 ? " 🚀 (gatilho)" : ""}</li>`).join("")}</ol>
  </div>`).join("");

  const simbolos = ["✅ atendido", "❌ não atendido", "⚪ sem histórico", "🔒 aguarda a etapa do tempo gráfico maior", "🚀 gatilho de compra ativo"];
  const tempos = tipo => [...(usos.get(tipo) || [])]
    .map(tempo => TEMPOS_LEGENDA[tempo] || tempo).join(", ");
  if (usos.has("SRSI_K") && usos.has("CRUZAMENTO")) {
    simbolos.push(`🟢⬆️ K cruzou D para cima · 🔴⬇️ K cruzou D para baixo (StochRSI ${tempos("SRSI_K")})`);
  }
  if (usos.has("DIVERGENCIA_RSI")) {
    simbolos.push(`🔀⬆️ divergência de alta · 🔀⬇️ divergência de baixa (RSI ${tempos("DIVERGENCIA_RSI")})`);
  }
  const faixas = (familia, usado) => usado
    ? (config.sinais_entrada?.visualizacao_indicadores?.[familia] || [])
      .map(faixa => `${faixa.icone} ${faixa.rotulo || faixa.descricao || `até ${faixa.maximo}`}`).join(" · ")
    : "";
  const faixasRsi = faixas("RSI", usos.has("RSI") || usos.has("DIVERGENCIA_RSI"));
  const faixasSrsi = faixas("SRSI", usos.has("SRSI_K") || usos.has("SRSI_D"));

  return `<div class="grade">${estrategias}</div>
    <div class="nota">${simbolos.map(escaparHtml).join(" · ")}</div>
    ${faixasRsi ? `<div class="nota">RSI: ${escaparHtml(faixasRsi)}</div>` : ""}
    ${faixasSrsi ? `<div class="nota">StochRSI: ${escaparHtml(faixasSrsi)}</div>` : ""}`;
}

async function iniciarRadar() {
  const status = document.getElementById("status-carregamento");
  status.innerText = "⏳ Sincronizando dados ao vivo...";
  try {
    const { config, ativos } = await carregarDadosRadar();
    configAtualRadar = config;
    const macro = config.macro || {};
    document.getElementById("macro-banner").innerHTML =
      `🧭 <strong>Termômetro Macro (${escaparHtml(macro.cenario_juros || "")}):</strong> ${escaparHtml(macro.foco_alocacao || "")}`;
    document.getElementById("legenda-box").innerHTML = renderizarLegenda(config);
    renderizarTabelas(config, ativos);
    status.innerText = ativos.some(linha => !linha.Resultados_Estrategias)
      ? "⏳ Aguardando a próxima varredura das estratégias."
      : `✅ Radar ativo (${ativos.length} ativos selecionados nos filtros).`;
  } catch (erro) {
    status.innerText = "⚠️ Erro ao carregar dados do repositório.";
    console.error(erro);
  }
}
