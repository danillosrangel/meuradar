const RADAR_CONFIG = {
  user: "danillosrangel",
  repo: "meuradar",
  branch: "main",
  rawBase: "https://raw." + "githubusercontent.com",
  apiBase: "https://api." + "github.com"
};

const FORMATO_BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

const PAGINAS_RADAR = [
  ["radar", "index.html", "📡 Radar"],
  ["estrategias", "estrategia.html", "🎯 Estratégias"],
  ["filtros", "filtros.html", "⚙️ Filtros"],
  ["carteira", "carteira.html", "💼 Carteira & Pilares"],
  ["agente", "agente.html", "🧭 Agente"]
];

function injetarBaseUI(paginaAtiva) {
  const estilo = document.createElement("link");
  estilo.rel = "stylesheet";
  estilo.href = "tema.css?v=1";
  // Antes dos estilos da página, para que ela possa sobrescrever o tema.
  document.head.prepend(estilo);

  const nav = document.createElement("nav");
  nav.innerHTML = PAGINAS_RADAR.map(([id, url, rotulo]) =>
    `<a href="${url}"${paginaAtiva === id ? ' class="ativo"' : ""}>${rotulo}</a>`
  ).join("");
  document.body.prepend(nav);
}

// Os valores do CSV usam ponto decimal e vírgula de milhar.
function formatarValorIndicador(texto, unidade = "") {
  if (texto === undefined || texto === null || texto === "" || texto === "—") return "—";
  let formatado = String(texto).replace(/-?\d[\d,]*(\.\d+)?/, (numero, fracao) => {
    const casas = fracao ? fracao.length - 1 : 0;
    return Number(numero.replace(/,/g, "")).toLocaleString("pt-BR", {
      minimumFractionDigits: casas, maximumFractionDigits: casas
    });
  }).replace(/^\$/, "USDT ");
  if (formatado === String(texto) && !/\d/.test(formatado)) return formatado;
  if (unidade === "%" && !formatado.endsWith("%")) formatado += "%";
  if (unidade === "x" && !formatado.endsWith("x")) formatado += "x";
  return formatado;
}

function formatarMomento(momento) {
  const partes = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}:\d{2}))?/.exec(momento || "");
  if (!partes) return "";
  return `${partes[3]}/${partes[2]}/${partes[1]}${partes[4] ? ` ${partes[4]}` : ""}`;
}
function parseCsvNativo(texto) {
  const linhas = [];
  let linha = [];
  let campo = "";
  let dentroAspas = false;
  const terminarCampo = () => { linha.push(campo.trim()); campo = ""; };
  const terminarLinha = () => {
    terminarCampo();
    if (linha.some(valor => valor !== "")) linhas.push(linha);
    linha = [];
  };
  for (let i = 0; i < texto.length; i++) {
    const caractere = texto[i];
    if (dentroAspas) {
      if (caractere === '"' && texto[i + 1] === '"') {
        campo += '"';
        i++;
      } else if (caractere === '"') {
        dentroAspas = false;
      } else {
        campo += caractere;
      }
    } else if (caractere === '"' && campo.trim() === "") {
      dentroAspas = true;
    } else if (caractere === ",") {
      terminarCampo();
    } else if (caractere === "\n" || caractere === "\r") {
      terminarLinha();
      if (caractere === "\r" && texto[i + 1] === "\n") i++;
    } else {
      campo += caractere;
    }
  }
  if (dentroAspas) throw new Error("CSV inválido: campo entre aspas não foi fechado.");
  if (campo || linha.length) terminarLinha();
  if (linhas.length < 2) return [];
  const cabecalhos = linhas[0];
  return linhas.slice(1).map(valores => {
    const obj = {};
    cabecalhos.forEach((col, i) => {
      obj[col] = valores[i] || "—";
    });
    return obj;
  });
}

function obterLiquidezExibicao(linha, config, classeId) {
  const classe = config.classes[classeId];
  const definicao = config.indicadores.prontos.Liquidez;
  const moeda = definicao.unidade_por_fonte[classe.fonte].split("/")[0];
  const fontes = {
    fundamentus_acoes: { classes: ["acoes_b3"], descricao: "Volume financeiro médio diário dos últimos dois meses, informado pelo Fundamentus.", estimada: false },
    fundamentus_fii: { classes: ["fii_b3"], descricao: "Liquidez financeira informada pelo Fundamentus para o fundo.", estimada: false },
    brapi: { classes: ["fii_b3", "etf_b3"], descricao: "Estimativa: preço × volume informado pela Brapi; pode incluir um pregão em andamento.", estimada: true },
    yahoo_3m: { classes: ["acoes_sp500"], descricao: "Estimativa: preço atual × quantidade média diária dos últimos três meses, pelo Yahoo Finance.", estimada: true },
    binance_7d: { classes: ["cripto_binance"], descricao: "Volume financeiro dos últimos sete dias corridos dividido por sete, informado pela Binance.", estimada: false }
  };
  const fonte = fontes[linha.Parametros_Liquidez];
  if (Number(linha.Versao_Liquidez) !== 4 || !fonte || !fonte.classes.includes(classe.fonte)) {
    return { texto: "—", descricao: "Aguardando nova varredura para atualizar o volume financeiro.", disponivel: false };
  }
  const descricao = fonte.descricao;
  if (!linha.Liquidez || linha.Liquidez === "—") {
    return { texto: "—", descricao: `Volume financeiro indisponível. ${descricao}`, disponivel: false };
  }
  const partes = /^(R\$|US\$|USDT) ([\d,]+(?:\.\d+)?)\/dia$/.exec(linha.Liquidez);
  if (!partes || partes[1] !== moeda) {
    console.error("Liquidez em formato ou unidade inválida:", linha.Liquidez);
    return { texto: "—", descricao: "Valor ou unidade de liquidez inválido; aguarde nova varredura.", disponivel: false };
  }
  const numero = Number(partes[2].replace(/,/g, ""));
  if (!Number.isFinite(numero)) {
    console.error("Valor de liquidez inválido:", linha.Liquidez);
    return { texto: "—", descricao: "Valor de liquidez inválido; aguarde nova varredura.", disponivel: false };
  }
  const valor = numero.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return { texto: `${fonte.estimada ? "≈ " : ""}${moeda} ${valor}/dia`, descricao, disponivel: true };
}

function obterValorTotalExibicao(linha, config, classeId) {
  const fonte = config.classes[classeId].fonte;
  const etf = fonte === "etf_b3";
  const cripto = fonte === "cripto_binance";
  const moeda = cripto || fonte === "acoes_sp500" ? "US$" : "R$";
  const rotulo = etf ? "Patrimônio líquido (AUM)" : "Capitalização de mercado";
  const descricao = etf
    ? "Patrimônio líquido total do ETF, atualizado diariamente pela ETFs Brasil."
    : fonte === "fii_b3"
      ? "Capitalização de mercado informada pela fonte."
      : cripto
        ? "Capitalização em dólares informada pela CoinGecko, com CoinPaprika como fonte alternativa."
        : "Capitalização de mercado informada pela fonte.";
  const valor = linha.Valor_Total !== undefined
    ? linha.Valor_Total
    : linha.Valor_Mercado;
  if (valor === undefined || valor === "" || valor === "—" || valor === null) {
    return {
      texto: "—",
      rotulo,
      descricao: `${rotulo} indisponível. ${descricao}`
    };
  }
  const numero = Number(valor);
  if (!Number.isFinite(numero) || numero <= 0) {
    console.error("Valor total inválido:", valor);
    return { texto: "—", rotulo, descricao: `Valor total inválido. ${descricao}` };
  }
  return {
    texto: `${moeda} ${numero.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`,
    rotulo,
    descricao
  };
}

async function carregarDadosRadar({ publicado = false } = {}) {
  const ts = Date.now();
  const isLocal = !publicado && typeof window !== "undefined" && (
    window.location.protocol === "file:" ||
    window.location.hostname === "localhost" ||
    window.location.hostname === "127.0.0.1"
  );

  const arquivos = ["config_filtros.json", "painel_mercado.csv", "estrategias.json"];
  let respostas;
  if (isLocal) {
    try {
      respostas = await Promise.all(arquivos.map(arquivo => fetch(`./${arquivo}?t=${ts}`)));
    } catch (_) {
      respostas = null;
    }
  }

  if (!respostas || respostas.some(resposta => !resposta.ok)) {
    const base = `${RADAR_CONFIG.rawBase}/${RADAR_CONFIG.user}/${RADAR_CONFIG.repo}/${RADAR_CONFIG.branch}`;
    respostas = await Promise.all(arquivos.map(arquivo => fetch(`${base}/${arquivo}?t=${ts}`)));
  }

  if (respostas.some(resposta => !resposta.ok)) {
    throw new Error("Falha ao buscar arquivos do repositório.");
  }

  const [respCfg, respCsv, respEstrategias] = respostas;
  const config = await respCfg.json();
  config.estrategias = (await respEstrategias.json()).estrategias;
  const csvTexto = await respCsv.text();
  const ativos = parseCsvNativo(csvTexto);
  if (typeof aplicarResultadosTeste === "function") aplicarResultadosTeste(ativos, config);

  return { config, ativos };
}


async function salvarConfigGitHub(novoConfig, mensagemCommit, edicaoParcial = null, arquivo = "config_filtros.json") {
  let token = localStorage.getItem("gh_pat_radar");
  if (!token) {
    token = prompt("🔐 Área Administrativa: cole seu GitHub Token (Contents: Read & Write) para salvar:");
    if (!token) return false;
    token = token.trim();
    localStorage.setItem("gh_pat_radar", token);
  }

  const apiUrl = `${RADAR_CONFIG.apiBase}/repos/${RADAR_CONFIG.user}/${RADAR_CONFIG.repo}/contents/${arquivo}`;
  const getResp = await fetch(`${apiUrl}?ref=${RADAR_CONFIG.branch}`, {
    headers: { Authorization: `Bearer ${token}` }
  });

  if (!getResp.ok) {
    localStorage.removeItem("gh_pat_radar");
    alert("❌ Token inválido ou sem permissão de escrita.");
    return false;
  }

  const fileData = await getResp.json();
  if (edicaoParcial) {
    const atual = JSON.parse(decodeURIComponent(escape(atob(fileData.content.replace(/\s/g, "")))));
    for (const chave of edicaoParcial.secoes) {
      if (JSON.stringify(atual[chave]) !== JSON.stringify(edicaoParcial.base[chave])) {
        throw new Error("Estas configurações foram alteradas em outra sessão. Atualize a página antes de salvar.");
      }
      atual[chave] = novoConfig[chave];
    }
    novoConfig = atual;
  } else if (arquivo === "config_filtros.json") {
    const { estrategias, ...semEstrategias } = novoConfig;
    novoConfig = semEstrategias;
  }
  const conteudoBase64 = btoa(unescape(encodeURIComponent(JSON.stringify(novoConfig, null, 2))));

  const putResp = await fetch(apiUrl, {
    method: "PUT",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      message: mensagemCommit,
      content: conteudoBase64,
      sha: fileData.sha,
      branch: RADAR_CONFIG.branch
    })
  });

  if (!putResp.ok) {
    localStorage.removeItem("gh_pat_radar");
    alert("❌ Erro ao gravar no GitHub.");
    return false;
  }
  return true;
}
