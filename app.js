const RADAR_CONFIG = {
  user: "danillosrangel",
  repo: "meuradar",
  branch: "main",
  rawBase: "https://raw." + "githubusercontent.com",
  apiBase: "https://api." + "github.com"
};

const FORMATO_BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });

const ESTILOS_GLOBAIS = `
  :root {
    --bg: #0d1117; --card: #161b22; --border: #30363d;
    --text: #e6edf3; --muted: #8b949e; --accent: #2f81f7;
    --green: #3fb950; --red: #f85149;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { background: var(--bg); color: var(--text); padding: 20px; max-width: 1250px; margin: 0 auto; }
  nav {
    display: flex; gap: 12px; margin-bottom: 22px; padding-bottom: 14px;
    border-bottom: 1px solid var(--border); flex-wrap: wrap; align-items: center;
  }
  nav a {
    text-decoration: none; color: var(--muted); font-weight: 600;
    padding: 8px 16px; border-radius: 8px; border: 1px solid transparent; transition: 0.2s;
  }
  nav a:hover { color: var(--text); background: var(--card); }
  nav a.ativo { color: var(--text); background: var(--card); border-color: var(--accent); }
  h1 { font-size: 1.55rem; margin-bottom: 6px; }
  .subtitle { color: var(--muted); font-size: 0.9rem; margin-bottom: 18px; }
  .macro-banner {
    background: #1c2432; border-left: 4px solid var(--accent);
    padding: 14px 16px; border-radius: 6px; margin-bottom: 18px; font-size: 0.95rem; line-height: 1.45;
  }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
  button {
    background: var(--accent); color: #fff; border: none; padding: 9px 14px;
    border-radius: 6px; font-weight: 600; cursor: pointer; font-size: 0.88rem;
  }
  button.secondary { background: #21262d; border: 1px solid var(--border); }
  button.save-gh { background: var(--green); color: #0d1117; }
  button:hover { opacity: 0.9; }
`;

function injetarBaseUI(paginaAtiva) {
  const styleTag = document.createElement("style");
  styleTag.textContent = ESTILOS_GLOBAIS;
  document.head.appendChild(styleTag);

  const nav = document.createElement("nav");
  nav.innerHTML = `
    <a href="index.html" class="${paginaAtiva === 'radar' ? 'ativo' : ''}">📡 Radar de Mercado</a>
    <a href="carteira.html" class="${paginaAtiva === 'carteira' ? 'ativo' : ''}">💼 Carteira & Pilares</a>
    <a href="agente.html" class="${paginaAtiva === 'agente' ? 'ativo' : ''}">🧭 Agente</a>
  `;
  document.body.prepend(nav);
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

  let respCfg, respCsv;
  if (isLocal) {
    try {
      [respCfg, respCsv] = await Promise.all([
        fetch(`./config_filtros.json?t=${ts}`),
        fetch(`./painel_mercado.csv?t=${ts}`)
      ]);
    } catch (_) {
      respCfg = respCsv = null;
    }
  }

  if (!respCfg || !respCfg.ok || !respCsv || !respCsv.ok) {
    [respCfg, respCsv] = await Promise.all([
      fetch(`${RADAR_CONFIG.rawBase}/${RADAR_CONFIG.user}/${RADAR_CONFIG.repo}/${RADAR_CONFIG.branch}/config_filtros.json?t=${ts}`),
      fetch(`${RADAR_CONFIG.rawBase}/${RADAR_CONFIG.user}/${RADAR_CONFIG.repo}/${RADAR_CONFIG.branch}/painel_mercado.csv?t=${ts}`)
    ]);
  }

  if (!respCfg.ok || !respCsv.ok) {
    throw new Error("Falha ao buscar arquivos do repositório.");
  }

  const config = await respCfg.json();
  const csvTexto = await respCsv.text();
  const ativos = parseCsvNativo(csvTexto);

  return { config, ativos };
}


async function salvarConfigGitHub(novoConfig, mensagemCommit, edicaoParcial = null) {
  let token = localStorage.getItem("gh_pat_radar");
  if (!token) {
    token = prompt("🔐 Área Administrativa: cole seu GitHub Token (Contents: Read & Write) para salvar:");
    if (!token) return false;
    token = token.trim();
    localStorage.setItem("gh_pat_radar", token);
  }

  const apiUrl = `${RADAR_CONFIG.apiBase}/repos/${RADAR_CONFIG.user}/${RADAR_CONFIG.repo}/contents/config_filtros.json`;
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
