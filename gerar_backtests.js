"use strict";

// Calcula no GitHub Actions o resumo do backtest de todos os ativos, com o mesmo motor do navegador.
const fs = require("node:fs");
const path = require("node:path");
const Backtest = require("./backtest.js");

const ARQUIVO_RESUMO = "resultados_backtest.json";

function resumirBacktest(backtest) {
  const dados = backtest.resultado;
  const acumulacao = dados.acumulacao;
  return {
    inicio: backtest.inicio,
    fim: backtest.fim,
    sinais: dados.sinais,
    datas_sinais: backtest.graficos.precos.filter(item => item.gatilho).map(item => item.data),
    compras: acumulacao.compras,
    total_aportado_brl: arredondar(acumulacao.total_aportado_brl),
    patrimonio_final_brl: arredondar(acumulacao.patrimonio_final_brl),
    valorizacao_percentual: arredondar(acumulacao.valorizacao_percentual),
    horizontes: Object.fromEntries(Object.entries(dados.horizontes).map(([periodos, item]) =>
      [periodos, { ...item, retorno_medio: arredondar(item.retorno_medio) }]))
  };
}

function arredondar(valor) {
  return Number.isFinite(valor) ? Math.round(valor * 100) / 100 : null;
}

function listarHistoricos(diretorio) {
  if (!fs.existsSync(diretorio)) return [];
  return fs.readdirSync(diretorio, { withFileTypes: true }).flatMap(item => {
    const caminho = path.join(diretorio, item.name);
    return item.isDirectory() ? listarHistoricos(caminho) : caminho.endsWith(".json") ? [caminho] : [];
  }).sort();
}

function gerarResumo(config, historicos) {
  const simulacao = {
    ...config.simulacao_acumulacao,
    modo_caixa: "ilimitado",
    capital_inicial_brl: 0,
    aporte_mensal_brl: 0,
    valor_compra_brl: config.simulacao_acumulacao?.valor_compra_brl
      ?? config.simulacao_acumulacao?.aporte_mensal_brl
  };
  const configSimulacao = { ...config, simulacao_acumulacao: simulacao };
  const estrategias = {};
  let falhas = 0;
  for (const perfil of (config.estrategias || []).filter(item => item.ativa)) {
    const ativos = {};
    for (const historico of historicos) {
      try {
        const backtest = new Backtest(historico, perfil, configSimulacao).executar();
        ativos[`${historico.fonte}:${historico.ticker}`] = resumirBacktest(backtest);
      } catch (erro) {
        falhas += 1;
        console.error(`Backtest de ${historico.ticker} falhou: ${erro.message}`);
      }
    }
    estrategias[perfil.id] = { nome: perfil.nome, revisao: perfil.revisao, ativos };
  }
  return {
    resumo: { versao: 1, valor_compra_brl: simulacao.valor_compra_brl, estrategias },
    falhas
  };
}

if (require.main === module) {
  const ler = arquivo => JSON.parse(fs.readFileSync(arquivo, "utf8"));
  const config = ler("config_filtros.json");
  config.estrategias ||= ler("estrategias.json").estrategias;
  const historicos = listarHistoricos("historicos_backtest").map(ler);
  const { resumo, falhas } = gerarResumo(config, historicos);
  fs.writeFileSync(ARQUIVO_RESUMO, `${JSON.stringify(resumo)}\n`);
  console.log(`Resumo de backtest: ${historicos.length} históricos, ${falhas} falha(s).`);
}

module.exports = { gerarResumo, resumirBacktest };
