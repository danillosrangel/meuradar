// Carteira por pilares: distribuição do aporte e ativos com gatilho de compra ativo.
class Carteira {
  static PILARES = {
    Acoes: { titulo: "🚀 Ações", fontes: ["acoes_b3", "acoes_sp500"] },
    FII: { titulo: "🏢 FIIs", fontes: ["fii_b3"] },
    ETF: { titulo: "📦 ETFs", fontes: ["etf_b3"] },
    Cripto: { titulo: "🪙 Cripto", fontes: ["cripto_binance"] }
  };

  constructor(config, ativos) {
    this.config = config;
    this.ativos = ativos;
    const alocacao = config.alocacao_pilares || {};
    this.alocacao = Object.fromEntries(
      Object.keys(Carteira.PILARES).map(id => [id, Number(alocacao[id] ?? 25)]));
  }

  get soma() {
    return Object.values(this.alocacao).reduce((total, valor) => total + valor, 0);
  }

  classesDoPilar(pilar) {
    return Object.entries(this.config.classes || {})
      .filter(([, classe]) => Carteira.PILARES[pilar].fontes.includes(classe.fonte));
  }

  gatilhosAtivos(pilar) {
    const classes = new Set(this.classesDoPilar(pilar).map(([id]) => id));
    const revisoes = new Map((this.config.estrategias || [])
      .filter(perfil => perfil.ativa).map(perfil => [perfil.id, perfil.revisao]));
    return this.ativos.filter(linha => classes.has(linha.Classe)).filter(linha => {
      try {
        return lerResultadosEstrategias(linha)
          .some(item => item.compra && revisoes.get(item.id) === item.revisao);
      } catch (erro) {
        console.error(`Resultados inválidos para ${linha.Ativo}.`, erro);
        return false;
      }
    });
  }
}

let carteira = null;

function renderizarPilares() {
  document.getElementById("pilares").innerHTML = Object.entries(Carteira.PILARES).map(([id, pilar]) => {
    const classes = carteira.classesDoPilar(id).map(([, classe]) => classe.nome).join(" · ");
    const destaques = carteira.gatilhosAtivos(id).slice(0, 5).map(linha =>
      `<li><a href="ativo.html?${escaparEstrategia(new URLSearchParams({ classe: linha.Classe, ativo: linha.Ativo }))}">${escaparEstrategia(linha.Ativo)}</a> (${escaparEstrategia(formatarValorIndicador(linha.Preco))})</li>`
    ).join("");
    return `<div class="card pilar-card">
      <div class="barra"><h3>${pilar.titulo}</h3><output id="lbl-${id}"></output></div>
      <input type="range" id="rng-${id}" data-pilar="${id}" min="0" max="100" step="5" value="${carteira.alocacao[id]}" aria-label="Percentual de ${pilar.titulo}">
      <div class="val-brl" id="brl-${id}"></div>
      <div class="nota">${escaparEstrategia(classes || "Nenhuma classe configurada")}</div>
      <div class="top-picks"><strong>🚀 Gatilhos ativos agora</strong>
        ${destaques ? `<ul>${destaques}</ul>` : '<span class="nota">Nenhum gatilho ativo.</span>'}</div>
    </div>`;
  }).join("");
  recalcular();
}

function recalcular() {
  if (!carteira) return;
  const aporte = parseFloat(document.getElementById("aporte-total").value) || 0;
  for (const [id, percentual] of Object.entries(carteira.alocacao)) {
    document.getElementById(`rng-${id}`).value = percentual;
    document.getElementById(`lbl-${id}`).textContent = `${percentual}%`;
    document.getElementById(`brl-${id}`).textContent = FORMATO_BRL.format(aporte * percentual / 100);
  }
  const badge = document.getElementById("soma-badge");
  badge.textContent = `Total: ${carteira.soma}%`;
  badge.className = `soma-badge ${carteira.soma === 100 ? "soma-ok" : "soma-erro"}`;
  document.getElementById("salvar-alocacao").disabled = carteira.soma !== 100;
}

function distribuirIgualmente() {
  if (!carteira) return;
  for (const id of Object.keys(carteira.alocacao)) carteira.alocacao[id] = 25;
  recalcular();
}

async function salvarAlocacao() {
  if (!carteira || carteira.soma !== 100) return;
  const status = document.getElementById("status-carteira");
  const novaConfig = { ...carteira.config, alocacao_pilares: { ...carteira.alocacao } };
  try {
    status.textContent = "Salvando...";
    const salvou = await salvarConfigGitHub(novaConfig,
      `Atualiza pilares (${Object.values(carteira.alocacao).join("/")}) via Carteira Web`,
      { secoes: ["alocacao_pilares"], base: carteira.config });
    if (salvou) carteira.config = novaConfig;
    status.textContent = salvou ? "✅ Proporções salvas." : "Alterações não salvas.";
  } catch (erro) {
    status.textContent = `❌ ${erro.message}`;
  }
}

async function iniciarCarteira() {
  try {
    const { config, ativos } = await carregarDadosRadar();
    carteira = new Carteira(config, ativos);
    const macro = config.macro || {};
    document.getElementById("macro-banner").innerHTML =
      `🧭 <strong>Diretriz Macro (${escaparEstrategia(macro.cenario_juros || "")}):</strong> ${escaparEstrategia(macro.foco_alocacao || "")}`;
    document.getElementById("pilares").oninput = evento => {
      const id = evento.target.dataset.pilar;
      if (!id) return;
      carteira.alocacao[id] = Number(evento.target.value);
      recalcular();
    };
    renderizarPilares();
    document.getElementById("status-carregamento").textContent = "✅ Proporções oficiais carregadas.";
  } catch (erro) {
    document.getElementById("status-carregamento").textContent = "⚠️ Erro ao carregar dados da carteira.";
    console.error(erro);
  }
}
