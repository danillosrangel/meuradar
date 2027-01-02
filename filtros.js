// Editor de classes e perfis de filtros: uma classe por vez e uma linha por indicador.
const estadoFiltros = { base: null, classes: {}, perfis: {}, classeId: "", destaque: "" };

const ROTULOS_SEM_FILTRO = ["Ativo", "Status"];

function obterOperadoresIndicador(config, grupo, id) {
  const definicao = obterDefinicaoIndicador(config, grupo, id);
  return (definicao.operadores || [])
    .map(chave => [chave, (config.indicadores.operadores || {})[chave]])
    .filter(([, operador]) => operador);
}

function criarRegraPadrao(config, grupo, id) {
  const [operadorId] = obterOperadoresIndicador(config, grupo, id)[0] || [];
  const quantidade = Number(config.indicadores.operadores?.[operadorId]?.valores) || 0;
  return {
    ativo: false,
    operador: operadorId,
    ...(quantidade === 2 ? { min: 0, max: 0 } : {}),
    ...(quantidade === 1 ? { valor: 0 } : {})
  };
}

function proximoIdIndicador(perfis, tipo) {
  const prefixo = tipo.toLowerCase();
  const usados = new Set(Object.values(perfis).flatMap(perfil => [
    ...Object.keys(perfil.indicadores_prontos || {}),
    ...(perfil.indicadores_criados || []).map(item => item.id)
  ]));
  let sequencia = 1;
  while (usados.has(`${prefixo}_${sequencia}`)) sequencia++;
  return `${prefixo}_${sequencia}`;
}

function gerarIdUnico(mapa, prefixo) {
  let id = prefixo;
  let sufixo = 2;
  while (mapa[id]) id = `${prefixo}_${sufixo++}`;
  return id;
}

// Faixa do controle deslizante conforme a unidade; cresce para acomodar o valor atual.
function limitesDeslizante(unidade, grupo, valor) {
  let [minimo, maximo, passo] = [0, 100, 1];
  if (grupo === "criados") return [0, 100, 1];
  if (unidade === "%") [minimo, maximo, passo] = [-50, 100, 0.5];
  else if (unidade === "x") [minimo, maximo, passo] = [0, 50, 0.1];
  else if (unidade.includes("/dia") || unidade.includes("/24h")) [minimo, maximo, passo] = [0, 100_000_000, 500_000];
  else if (unidade) [minimo, maximo, passo] = [0, 1000, 1];
  const numero = Number(valor) || 0;
  return [Math.min(minimo, numero), Math.max(maximo, numero * 2), passo];
}

function campoFiltro(atributos, valor, rotulo, [minimo, maximo, passo], unidade = "") {
  const dados = `${atributos} value="${escaparHtml(valor)}"`;
  return `<div class="campo"><span>${rotulo}: <output>${escaparHtml(formatarComUnidade(valor, unidade))}</output></span>
    <div class="deslizante">
      <input type="range" min="${minimo}" max="${maximo}" step="${passo}" ${dados} data-unidade="${escaparHtml(unidade)}" aria-label="${rotulo}">
      <input type="number" step="any" required ${dados} data-unidade="${escaparHtml(unidade)}" aria-label="${rotulo}">
    </div></div>`;
}

function selecionarOpcoes(opcoes, selecionada) {
  return opcoes.map(([valor, rotulo]) =>
    `<option value="${escaparHtml(valor)}"${valor === selecionada ? " selected" : ""}>${escaparHtml(rotulo)}</option>`
  ).join("");
}

function configEdicao() {
  return { ...estadoFiltros.base, classes: estadoFiltros.classes, perfis_filtros: estadoFiltros.perfis };
}

function classeAtual() {
  return estadoFiltros.classes[estadoFiltros.classeId];
}

function perfilAtual() {
  return estadoFiltros.perfis[classeAtual()?.perfil_filtro];
}

function renderizarIndicador(grupo, id) {
  const config = configEdicao();
  const classe = classeAtual();
  const perfil = perfilAtual();
  const estado = grupo === "criados"
    ? perfil.indicadores_criados.find(item => item.id === id)
    : perfil.indicadores_prontos[id];
  const idDefinicao = grupo === "criados" ? estado.tipo : id;
  const definicao = obterDefinicaoIndicador(config, grupo, idDefinicao);
  const configuracao = obterConfiguracaoClasse(config, estadoFiltros.classeId);
  const metadados = obterMetadadosIndicador(config, estadoFiltros.classeId, id, true);
  const unidade = grupo === "prontos"
    ? obterUnidadeIndicador(config, { ...configuracao, fonte: classe.fonte }, id, "prontos") : "";
  const dados = `data-grupo="${grupo}" data-indicador="${escaparHtml(id)}"`;
  const operadores = obterOperadoresIndicador(config, grupo, idDefinicao);
  const filtro = estado.filtro || criarRegraPadrao(config, grupo, idDefinicao);
  const podeFiltrar = operadores.length && estado.tipo !== "EMA";

  let parametros = "";
  if (definicao.periodo && definicao.timeframes) {
    parametros = campoFiltro(`${dados} data-campo="periodo"`, estado.periodo, "Período",
      [definicao.periodo.min, Math.min(definicao.periodo.max, Math.max(50, estado.periodo * 2)), 1]) +
      `<label class="campo">Tempo gráfico<select ${dados} data-campo="timeframe">${selecionarOpcoes(
        Object.entries(definicao.timeframes).map(([chave, tempo]) => [chave, tempo.rotulo]), estado.timeframe)}</select></label>`;
  }

  let regra = "";
  if (podeFiltrar && filtro.ativo) {
    const operador = config.indicadores.operadores[filtro.operador] || operadores[0][1];
    const campos = operador.valores === 2 ? [["min", "Mínimo"], ["max", "Máximo"]]
      : operador.valores === 1 ? [["valor", "Valor"]] : [];
    regra = `<label class="campo">Condição<select ${dados} data-campo="operador">${selecionarOpcoes(
      operadores.map(([chave, item]) => [chave, item.rotulo]), filtro.operador)}</select></label>` +
      campos.map(([campo, rotulo]) => campoFiltro(`${dados} data-campo="${campo}"`, filtro[campo] ?? 0, rotulo,
        limitesDeslizante(unidade, grupo, filtro[campo]), unidade)).join("");
  }

  const alternar = (campo, rotulo, marcado) =>
    `<label class="interruptor"><input type="checkbox" ${dados} data-campo="${campo}"${marcado ? " checked" : ""}> ${rotulo}</label>`;
  return `<div class="linha-indicador${estadoFiltros.destaque === id ? " destaque" : ""}" id="indicador-${escaparHtml(id)}">
    <div class="barra">
      <strong title="${escaparHtml(obterAjudaIndicador(metadados))}">${escaparHtml(metadados.rotulo)}</strong>
      <div class="chips">
        ${podeFiltrar ? alternar("ativo", "Filtrar", filtro.ativo) : ""}
        ${obterColunasFixas(perfilAtual().fonte).includes(id)
          ? "<span>Coluna fixa na tabela</span>" : alternar("exibir", "Mostrar na tabela", estado.exibir !== false)}
        <button type="button" class="danger" ${dados} data-acao="remover-indicador">Remover</button>
      </div>
    </div>
    ${parametros || regra ? `<div class="grade">${parametros}${regra}</div>` : ""}
  </div>`;
}

function opcoesNovosIndicadores() {
  const config = estadoFiltros.base;
  const perfil = perfilAtual();
  const disponiveis = config.fontes_dados[perfil.fonte]?.indicadores || Object.keys(config.indicadores.prontos);
  return [
    ...disponiveis
      .filter(id => !ROTULOS_SEM_FILTRO.includes(id) && !perfil.indicadores_prontos[id] && config.indicadores.prontos[id])
      .map(id => [`pronto:${id}`, config.indicadores.prontos[id].rotulo || id]),
    ...Object.entries(config.indicadores.criados || {}).map(([tipo, item]) => [`criado:${tipo}`, `${item.rotulo || tipo} (novo)`])
  ];
}

function renderizarFiltros() {
  const config = estadoFiltros.base;
  const classe = classeAtual();
  document.getElementById("abas-classes").innerHTML = Object.entries(estadoFiltros.classes).map(([id, item]) =>
    `<button type="button" class="chip${id === estadoFiltros.classeId ? " ativo" : ""}" data-classe="${escaparHtml(id)}">${escaparHtml(item.nome || id)}</button>`
  ).join("");
  const editor = document.getElementById("editor-filtros");
  if (!classe) {
    editor.innerHTML = '<p class="nota">Crie uma classe para configurar os filtros.</p>';
    return;
  }
  const fonte = config.fontes_dados[classe.fonte] || {};
  const compativeis = Object.entries(estadoFiltros.perfis).filter(([, perfil]) => perfil.fonte === classe.fonte);
  const perfil = perfilAtual();
  const compartilhado = Object.entries(estadoFiltros.classes)
    .filter(([id, item]) => id !== estadoFiltros.classeId && item.perfil_filtro === classe.perfil_filtro)
    .map(([, item]) => item.nome);
  const semUso = Object.entries(estadoFiltros.perfis).filter(([id]) =>
    !Object.values(estadoFiltros.classes).some(item => item.perfil_filtro === id));

  const cartaoClasse = `<section class="card">
    <h2>Classe</h2>
    <div class="grade">
      <label class="campo">Nome<input type="text" required data-classe-campo="nome" value="${escaparHtml(classe.nome)}"></label>
      <label class="campo">Fonte de dados<select data-classe-campo="fonte">${selecionarOpcoes(
    Object.entries(config.fontes_dados).map(([id, item]) => [id, item.rotulo]), classe.fonte)}</select></label>
      <label class="campo">Estratégia de seleção<select data-classe-campo="estrategia">${selecionarOpcoes(
    (fonte.estrategias || []).map(item => [item, item]), classe.estrategia)}</select></label>
      <label class="campo">Perfil de filtro<select data-classe-campo="perfil_filtro" required>${selecionarOpcoes(
    compativeis.map(([id, item]) => [id, item.nome]), classe.perfil_filtro)}</select></label>
      <div class="campo">Quantidade de ativos (Top N)
        <div class="deslizante">
          <input type="range" min="1" max="${Math.max(100, classe.top_n)}" data-classe-campo="top_n" value="${classe.top_n || 15}" aria-label="Top N">
          <input type="number" min="1" max="1000" required data-classe-campo="top_n" value="${classe.top_n || 15}" aria-label="Top N">
        </div></div>
    </div>
    <div class="chips">
      <button type="button" class="secondary" data-acao="duplicar-perfil">⧉ Duplicar perfil para esta classe</button>
      <button type="button" class="danger" data-acao="remover-classe">Remover classe</button>
    </div>
    ${semUso.length ? `<div class="chips nota">Perfis sem uso: ${semUso.map(([id, item]) =>
    `<button type="button" class="chip" data-acao="remover-perfil" data-perfil="${escaparHtml(id)}">${escaparHtml(item.nome)} ✕</button>`).join("")}</div>` : ""}
  </section>`;

  const indicadores = perfil
    ? [
      ...Object.keys(perfil.indicadores_prontos).filter(id => !ROTULOS_SEM_FILTRO.includes(id))
        .map(id => renderizarIndicador("prontos", id)),
      ...perfil.indicadores_criados.map(item => renderizarIndicador("criados", item.id))
    ].join("")
    : "";
  const cartaoPerfil = perfil ? `<section class="card">
    <label class="campo">Nome do perfil<input type="text" required data-perfil-campo="nome" value="${escaparHtml(perfil.nome)}"></label>
    ${compartilhado.length ? `<p class="nota">⚠️ Este perfil também é usado por: ${escaparHtml(compartilhado.join(", "))}.</p>` : ""}
    ${indicadores || '<p class="nota">Nenhum indicador neste perfil.</p>'}
    <div class="barra">
      <label class="campo">Adicionar indicador<select id="novo-indicador">${selecionarOpcoes(opcoesNovosIndicadores(), "")}</select></label>
      <button type="button" class="secondary" data-acao="adicionar-indicador">+ Adicionar</button>
    </div>
  </section>` : '<p class="card">Escolha um perfil compatível ou crie um para esta fonte.</p>';

  editor.innerHTML = cartaoClasse + cartaoPerfil;
}

function adicionarIndicador(valor) {
  const config = estadoFiltros.base;
  const perfil = perfilAtual();
  const [tipo, id] = valor.split(":");
  const grupo = tipo === "pronto" ? "prontos" : "criados";
  const definicao = obterDefinicaoIndicador(config, grupo, id);
  const indicador = { exibir: true, filtro: criarRegraPadrao(config, grupo, id) };
  if (definicao.periodo && definicao.timeframes) {
    indicador.periodo = definicao.periodo.padrao;
    indicador.timeframe = Object.keys(definicao.timeframes)[0];
  }
  if (!obterOperadoresIndicador(config, grupo, id).length) delete indicador.filtro;
  if (grupo === "prontos") {
    perfil.indicadores_prontos[id] = indicador;
    estadoFiltros.destaque = id;
  } else {
    const novo = { id: proximoIdIndicador(estadoFiltros.perfis, id), tipo: id, ...indicador };
    perfil.indicadores_criados.push(novo);
    estadoFiltros.destaque = novo.id;
  }
}

function aplicarCampoIndicador(alvo) {
  const perfil = perfilAtual();
  const { grupo, indicador: id, campo } = alvo.dataset;
  const estado = grupo === "criados"
    ? perfil.indicadores_criados.find(item => item.id === id)
    : perfil.indicadores_prontos[id];
  const idDefinicao = grupo === "criados" ? estado.tipo : id;
  if (campo === "exibir") estado.exibir = alvo.checked;
  else if (campo === "periodo") estado.periodo = Number(alvo.value);
  else if (campo === "timeframe") estado.timeframe = alvo.value;
  else {
    if (!estado.filtro) estado.filtro = criarRegraPadrao(estadoFiltros.base, grupo, idDefinicao);
    if (campo === "ativo") estado.filtro.ativo = alvo.checked;
    else if (campo === "operador") {
      const quantidade = estadoFiltros.base.indicadores.operadores[alvo.value].valores;
      const anterior = estado.filtro;
      estado.filtro = {
        ativo: anterior.ativo, operador: alvo.value,
        ...(quantidade === 2 ? { min: anterior.min ?? anterior.valor ?? 0, max: anterior.max ?? anterior.valor ?? 0 } : {}),
        ...(quantidade === 1 ? { valor: anterior.valor ?? anterior.min ?? 0 } : {})
      };
    } else estado.filtro[campo] = alvo.value === "" ? NaN : Number(alvo.value);
  }
}

// Um mesmo identificador calculado precisa ter os mesmos parâmetros em todos os perfis.
function separarIndicadorDivergente(id) {
  const perfil = perfilAtual();
  const indicador = perfil.indicadores_criados.find(item => item.id === id);
  if (!indicador) return;
  const divergente = Object.values(estadoFiltros.perfis).some(outro => outro !== perfil &&
    outro.indicadores_criados.some(item => item.id === id &&
      (item.tipo !== indicador.tipo || item.periodo !== indicador.periodo || item.timeframe !== indicador.timeframe)));
  if (divergente) indicador.id = proximoIdIndicador(estadoFiltros.perfis, indicador.tipo);
}

function validarRegraFiltro(config, regra, permitidos, id) {
  if (!regra || typeof regra.ativo !== "boolean" || !permitidos.includes(regra.operador)) {
    throw new Error(`Condição inválida para o indicador ${id}.`);
  }
  const quantidade = config.indicadores.operadores[regra.operador]?.valores;
  if (quantidade === 2 && (!Number.isFinite(regra.min) || !Number.isFinite(regra.max) || regra.min > regra.max)) {
    throw new Error(`Revise os limites mínimo e máximo de ${id}.`);
  }
  if (quantidade === 1 && !Number.isFinite(regra.valor)) {
    throw new Error(`Informe um valor de referência válido para ${id}.`);
  }
}

function validarConfigFiltros(config) {
  if (!Object.keys(config.classes).length) throw new Error("Mantenha ao menos uma classe de ativos.");
  for (const [classeId, classe] of Object.entries(config.classes)) {
    const fonte = config.fontes_dados[classe.fonte];
    const perfil = config.perfis_filtros[classe.perfil_filtro];
    if (!String(classe.nome || "").trim() || !Number.isInteger(classe.top_n) || classe.top_n < 1 || classe.top_n > 1000) {
      throw new Error(`Revise o nome e o Top N da classe ${classeId}.`);
    }
    if (!fonte || !perfil || perfil.fonte !== classe.fonte || !fonte.estrategias.includes(classe.estrategia)) {
      throw new Error(`Selecione estratégia e perfil compatíveis com a fonte em ${classe.nome}.`);
    }
  }
  const idsProntos = new Set(Object.values(config.perfis_filtros)
    .flatMap(perfil => Object.keys(perfil.indicadores_prontos || {})));
  const parametros = new Map();
  for (const [perfilId, perfil] of Object.entries(config.perfis_filtros)) {
    const fonte = config.fontes_dados[perfil.fonte];
    if (!String(perfil.nome || "").trim() || !fonte || !perfil.indicadores_prontos ||
        !Array.isArray(perfil.indicadores_criados)) {
      throw new Error(`Revise o nome e a fonte do perfil ${perfilId}.`);
    }
    for (const [id, estado] of Object.entries(perfil.indicadores_prontos)) {
      const definicao = config.indicadores.prontos[id];
      if (!definicao || !(fonte.indicadores || []).includes(id) || typeof estado?.exibir !== "boolean") {
        throw new Error(`O indicador ${id} não é válido para o perfil ${perfil.nome}.`);
      }
      if (estado.filtro) validarRegraFiltro(config, estado.filtro, definicao.operadores, id);
    }
    const idsUsados = new Set(Object.keys(perfil.indicadores_prontos));
    for (const indicador of perfil.indicadores_criados) {
      const definicao = config.indicadores.criados[indicador.tipo];
      if (!definicao || !/^[a-z][a-z0-9_]*_\d+$/.test(indicador.id) ||
          idsUsados.has(indicador.id) || idsProntos.has(indicador.id)) {
        throw new Error(`Identificador ou tipo inválido no perfil ${perfil.nome}.`);
      }
      idsUsados.add(indicador.id);
      if (!Number.isInteger(indicador.periodo) || indicador.periodo < definicao.periodo.min ||
          indicador.periodo > definicao.periodo.max || !definicao.timeframes[indicador.timeframe] ||
          typeof indicador.exibir !== "boolean") {
        throw new Error(`Revise os parâmetros do indicador ${indicador.id}.`);
      }
      const assinatura = JSON.stringify([indicador.tipo, indicador.periodo, indicador.timeframe]);
      if (parametros.has(indicador.id) && parametros.get(indicador.id) !== assinatura) {
        throw new Error(`O indicador ${indicador.id} tem parâmetros diferentes em mais de um perfil.`);
      }
      parametros.set(indicador.id, assinatura);
      if (indicador.filtro) validarRegraFiltro(config, indicador.filtro, definicao.operadores, indicador.id);
    }
  }
}

async function salvarFiltros(evento) {
  evento.preventDefault();
  const formulario = evento.target;
  const status = document.getElementById("status-filtros");
  if (!formulario.reportValidity()) return;
  const botao = document.getElementById("salvar-filtros");
  const novaConfig = clonarObjeto(configEdicao());
  try {
    validarConfigFiltros(novaConfig);
    status.textContent = "Salvando...";
    botao.disabled = true;
    const salvou = await salvarConfigGitHub(novaConfig, "Atualiza perfis de filtros do monitor", {
      secoes: ["classes", "perfis_filtros"], base: estadoFiltros.base
    });
    if (!salvou) {
      status.textContent = "Alterações não salvas.";
      return;
    }
    estadoFiltros.base = novaConfig;
    status.textContent = "✅ Filtros salvos. O monitor fará uma nova varredura automaticamente.";
  } catch (erro) {
    console.error("Falha ao salvar os filtros.", erro);
    status.textContent = erro.message;
  } finally {
    botao.disabled = false;
  }
}

function instalarEventosFiltros() {
  const pagina = document.getElementById("form-filtros");
  pagina.oninput = evento => {
    const alvo = evento.target;
    const classe = classeAtual();
    if (alvo.dataset.classeCampo) {
      classe[alvo.dataset.classeCampo] = alvo.dataset.classeCampo === "top_n" ? Number(alvo.value) : alvo.value;
    } else if (alvo.dataset.perfilCampo) {
      perfilAtual()[alvo.dataset.perfilCampo] = alvo.value;
    } else if (alvo.dataset.campo && ["range", "number"].includes(alvo.type)) {
      aplicarCampoIndicador(alvo);
    } else return;
    for (const par of alvo.parentElement.querySelectorAll?.('input[type="range"], input[type="number"]') || []) {
      if (par !== alvo) par.value = alvo.value;
    }
    const saida = alvo.closest?.(".campo")?.querySelector("output");
    if (saida) saida.textContent = formatarComUnidade(alvo.value, alvo.dataset.unidade);
  };
  pagina.onchange = evento => {
    const alvo = evento.target;
    const campoClasse = alvo.dataset.classeCampo;
    if (campoClasse === "fonte") {
      const classe = classeAtual();
      classe.fonte = alvo.value;
      classe.estrategia = estadoFiltros.base.fontes_dados[classe.fonte].estrategias[0];
      classe.perfil_filtro = Object.entries(estadoFiltros.perfis)
        .find(([, perfil]) => perfil.fonte === classe.fonte)?.[0] || "";
      renderizarFiltros();
    } else if (campoClasse === "perfil_filtro" || campoClasse === "nome") {
      renderizarFiltros();
    } else if (alvo.dataset.campo) {
      aplicarCampoIndicador(alvo);
      if (["periodo", "timeframe"].includes(alvo.dataset.campo) && alvo.dataset.grupo === "criados") {
        separarIndicadorDivergente(alvo.dataset.indicador);
      }
      if (alvo.type !== "range" && alvo.type !== "number") renderizarFiltros();
    }
  };
  pagina.onclick = evento => {
    const alvo = evento.target.closest("[data-acao], [data-classe]");
    if (!alvo) return;
    const status = document.getElementById("status-filtros");
    status.textContent = "";
    const { acao } = alvo.dataset;
    if (alvo.dataset.classe) {
      estadoFiltros.classeId = alvo.dataset.classe;
      estadoFiltros.destaque = "";
    } else if (acao === "adicionar-indicador") {
      const valor = document.getElementById("novo-indicador").value;
      if (valor) adicionarIndicador(valor);
    } else if (acao === "remover-indicador") {
      const perfil = perfilAtual();
      const { grupo, indicador } = alvo.dataset;
      if (grupo === "prontos") delete perfil.indicadores_prontos[indicador];
      else perfil.indicadores_criados = perfil.indicadores_criados.filter(item => item.id !== indicador);
    } else if (acao === "duplicar-perfil") {
      const origem = perfilAtual();
      const classe = classeAtual();
      const id = gerarIdUnico(estadoFiltros.perfis, `perfil_${gerarSlug(classe.nome) || "novo"}`);
      estadoFiltros.perfis[id] = origem
        ? { ...clonarObjeto(origem), nome: `${origem.nome} (cópia)` }
        : { nome: classe.nome, fonte: classe.fonte, indicadores_prontos: {}, indicadores_criados: [] };
      classe.perfil_filtro = id;
    } else if (acao === "remover-classe") {
      if (!confirm("Remover esta classe do monitor?")) return;
      delete estadoFiltros.classes[estadoFiltros.classeId];
      estadoFiltros.classeId = Object.keys(estadoFiltros.classes)[0] || "";
    } else if (acao === "remover-perfil") {
      delete estadoFiltros.perfis[alvo.dataset.perfil];
    } else if (acao === "adicionar-classe") {
      const nome = document.getElementById("nova-classe-nome").value.trim();
      const modelo = classeAtual() || Object.values(estadoFiltros.base.classes)[0];
      if (!nome || !modelo) {
        status.textContent = "Informe o nome da nova classe.";
        return;
      }
      const id = gerarIdUnico(estadoFiltros.classes, gerarSlug(nome) || "classe_nova");
      estadoFiltros.classes[id] = { ...clonarObjeto(modelo), nome };
      estadoFiltros.classeId = id;
      document.getElementById("nova-classe-nome").value = "";
    } else return;
    renderizarFiltros();
  };
  pagina.onsubmit = salvarFiltros;
}

function iniciarEditorFiltros(config, { classe, indicador } = {}) {
  estadoFiltros.base = config;
  estadoFiltros.classes = clonarObjeto(config.classes || {});
  estadoFiltros.perfis = clonarObjeto(config.perfis_filtros || {});
  estadoFiltros.classeId = estadoFiltros.classes[classe] ? classe : Object.keys(estadoFiltros.classes)[0] || "";
  estadoFiltros.destaque = indicador || "";
  for (const perfil of Object.values(estadoFiltros.perfis)) {
    perfil.indicadores_prontos ||= {};
    perfil.indicadores_criados ||= [];
  }
  renderizarFiltros();
}
