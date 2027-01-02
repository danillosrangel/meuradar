// Metadados e formatação de indicadores, compartilhados pelo painel e pelos filtros.
function escaparHtml(valor) {
  return String(valor ?? "").replace(/[&<>"']/g, caractere => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[caractere]);
}

function clonarObjeto(valor) {
  return JSON.parse(JSON.stringify(valor));
}

function gerarSlug(texto) {
  return String(texto).normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
}

function formatarModeloMensagem(modelo, valores) {
  return modelo.replace(/\{([a-z_]+)\}/g, (_, chave) => {
    if (!Object.prototype.hasOwnProperty.call(valores, chave)) {
      throw new Error(`Campo ${chave} ausente no modelo de mensagem.`);
    }
    return String(valores[chave]);
  });
}

function obterDefinicaoIndicador(config, grupo, id) {
  return ((config.indicadores || {})[grupo] || {})[id] || {};
}

function obterUnidadeIndicador(config, classe, id, grupo) {
  const chave = grupo === "criados" ? classe.tipo : id;
  const definicao = obterDefinicaoIndicador(config, grupo || "prontos", chave);
  const unidades = definicao.unidade_por_fonte || {};
  let unidade = unidades[classe.fonte] || definicao.unidade || "";
  const estado = (classe.indicadores_prontos || {})[id];
  if (grupo !== "criados" && estado && definicao.timeframes?.[estado.timeframe]?.unidade) {
    unidade = unidade.replace(/\/[^/]+$/, `/${definicao.timeframes[estado.timeframe].unidade}`);
  }
  return unidade;
}

function formatarComUnidade(numero, unidade = "") {
  const texto = Number(numero).toLocaleString("pt-BR", { maximumFractionDigits: 2 });
  if (unidade === "%" || unidade === "x") return `${texto}${unidade}`;
  const moeda = /^(R\$|US\$|USDT)(.*)$/.exec(unidade);
  if (moeda) return `${moeda[1]} ${texto}${moeda[2]}`;
  return unidade ? `${texto} ${unidade}` : texto;
}

function obterRotuloIndicador(config, classe, id, grupo, incluirParametros = false) {
  const definicao = obterDefinicaoIndicador(config, grupo || "prontos", id);
  const estado = grupo === "criados" ? classe : (classe.indicadores_prontos || {})[id] || {};
  let rotulo = estado.rotulo || definicao.rotulo || id;
  if (grupo === "criados") {
    if (definicao.exibir_parametros_no_rotulo === false && !incluirParametros) {
      rotulo = definicao.rotulo || estado.tipo || id;
    } else {
      const timeframe = definicao.timeframes && definicao.timeframes[estado.timeframe];
      rotulo += ` ${estado.periodo || ""}${timeframe ? ` ${timeframe.abreviatura}` : ""}`;
    }
  } else if (definicao.periodo && definicao.timeframes && estado.periodo && estado.timeframe) {
    const timeframe = definicao.timeframes[estado.timeframe];
    rotulo += ` ${estado.periodo}${timeframe ? ` ${timeframe.abreviatura}` : ""}`;
  }
  const unidade = obterUnidadeIndicador(config, classe, id, grupo);
  return unidade ? `${rotulo} (${unidade})` : rotulo;
}

function obterDescricaoIndicador(config, classe, id, grupo) {
  const chave = grupo === "criados" ? classe.tipo : id;
  const definicao = obterDefinicaoIndicador(config, grupo || "prontos", chave);
  if (grupo !== "criados") {
    const estado = (classe.indicadores_prontos || {})[id];
    const timeframe = definicao.timeframes?.[estado?.timeframe];
    return timeframe
      ? `${definicao.descricao || ""} Período ${estado.periodo}; gráfico ${timeframe.rotulo}.`
      : definicao.descricao || "";
  }
  const timeframe = definicao.timeframes && definicao.timeframes[classe.timeframe];
  return `${definicao.descricao || ""} Período ${classe.periodo}; gráfico ${timeframe ? timeframe.rotulo : classe.timeframe}.`;
}

function obterColunasFixas(fonte) {
  if (fonte === "etf_b3") return ["Impostos"];
  return ["acoes_b3", "acoes_sp500"].includes(fonte) ? ["DY"] : [];
}

function obterImpostoEtf(config, ativo) {
  const tributacao = config.tributacao_etf || {};
  const tipo = (tributacao.renda_fixa || []).includes(ativo) ? "renda_fixa" : "variavel";
  return tributacao.regras?.[tipo] || "—";
}

function obterConfiguracaoClasse(config, classeId, classeBase) {
  const classe = classeBase || config.classes[classeId];
  const perfil = (config.perfis_filtros || {})[classe.perfil_filtro] || {};
  return {
    ...classe,
    indicadores_prontos: perfil.indicadores_prontos || {},
    indicadores_criados: perfil.indicadores_criados || []
  };
}

function obterMetadadosIndicador(config, classeId, coluna, incluirParametros = false) {
  if (coluna === "Valor_Total") {
    const fonte = config.classes[classeId].fonte;
    const etf = fonte === "etf_b3";
    return {
      rotulo: etf ? "Patrimônio líquido (AUM)" : "Capitalização de mercado",
      descricao: etf
        ? "Patrimônio líquido total do ETF, atualizado diariamente pela ETFs Brasil."
        : fonte === "cripto_binance"
          ? "Capitalização em dólares informada pela CoinGecko, com CoinPaprika como fonte alternativa."
          : "Capitalização de mercado informada pela fonte.",
      numerico: true
    };
  }
  if (coluna === "Impostos") {
    return {
      rotulo: "Impostos",
      descricao: "Imposto de renda sobre o ganho conforme o tipo de ETF (pessoa física, sem day trade)."
    };
  }
  const metadadoSinal = config.sinais_entrada?.colunas?.[coluna];
  if (metadadoSinal) return metadadoSinal;

  let classe = obterConfiguracaoClasse(config, classeId);
  if (coluna === "Liquidez" && !classe.indicadores_prontos.Liquidez) {
    classe = { ...classe, indicadores_prontos: { ...classe.indicadores_prontos, Liquidez: {} } };
  }
  const criado = classe.indicadores_criados.find(indicador => indicador.id === coluna);
  return criado
    ? {
      rotulo: obterRotuloIndicador(
        config,
        incluirParametros ? { ...criado, fonte: classe.fonte } : criado,
        criado.tipo,
        "criados",
        incluirParametros
      ),
      descricao: obterDescricaoIndicador(config, criado, criado.tipo, "criados"),
      exemplo: obterDefinicaoIndicador(config, "criados", criado.tipo).exemplo
    }
    : {
      rotulo: obterRotuloIndicador(config, classe, coluna, "prontos"),
      descricao: obterDescricaoIndicador(config, classe, coluna, "prontos"),
      exemplo: obterDefinicaoIndicador(config, "prontos", coluna).exemplo
    };
}

function obterAjudaIndicador(metadados) {
  return [
    metadados.descricao || "",
    metadados.exemplo ? `Exemplo: ${metadados.exemplo}` : ""
  ].filter(Boolean).join(" ");
}

function formatarRegra(config, regra, unidade = "") {
  const operador = (config.indicadores.operadores || {})[regra.operador];
  if (!operador) return "";
  if (operador.valores === 0) return operador.rotulo.toLowerCase();
  const formatar = valor => formatarComUnidade(valor, unidade);
  if (operador.valores === 2) return `${operador.rotulo} ${formatar(regra.min)} e ${formatar(regra.max)}`;
  return `${operador.rotulo} ${formatar(regra.valor)}`;
}

// Regras ativas do perfil de uma classe, na mesma ordem usada pela edição de filtros.
function listarRegrasVigentes(config, classeId) {
  const classe = obterConfiguracaoClasse(config, classeId);
  const prontos = Object.entries(classe.indicadores_prontos)
    .filter(([, estado]) => estado.filtro?.ativo)
    .map(([id, estado]) => ({
      id, filtro: estado.filtro,
      unidade: obterUnidadeIndicador(config, classe, id, "prontos")
    }));
  const criados = classe.indicadores_criados
    .filter(indicador => indicador.filtro?.ativo)
    .map(indicador => ({ id: indicador.id, filtro: indicador.filtro, unidade: "" }));
  return [...prontos, ...criados].map(regra => {
    const meta = obterMetadadosIndicador(config, classeId, regra.id, true);
    return {
      id: regra.id,
      rotulo: meta.rotulo,
      descricao: meta.descricao,
      texto: formatarRegra(config, regra.filtro, regra.unidade)
    };
  });
}
