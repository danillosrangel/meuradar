const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const contexto = vm.createContext({ console });
for (const arquivo of ["estrategias_ui.js", "backtest_ui.js"]) {
  vm.runInContext(fs.readFileSync(arquivo, "utf8"), contexto);
}
const perfil = {
  id: "perfil_teste", revisao: "1", nome: "Perfil de teste",
  descricao: "Descrição do perfil", ativa: true,
  etapas: [{
    nome: "RSI", descricao: "Confirma tendência.", exemplo: "RSI acima de 50.",
    regra: { tipo: "RSI", periodo: 14, tempo: "1d", candle: "fechado", operador: "gte", valor: 50 }
  }]
};
const config = { estrategias: [perfil] };
const resultado = {
  versao: 2,
  inicio: "2020-01-01",
  fim: "2020-12-31",
  periodos: 200,
  resultado: {
    id: perfil.id,
    revisao: perfil.revisao,
    nome: perfil.nome,
    compra_atual: true,
    etapas_atuais: [{
      ...perfil.etapas[0],
      resultado: { ...perfil.etapas[0].regra, atendida: true, valor_atual: 60 }
    }],
    sinais: 2,
    dias_avaliaveis: 50,
    horizontes: Object.fromEntries([20, 60, 120].map(periodo =>
      [periodo, { amostra: 1, positivos: 1, retorno_medio: 5 }])
    ),
    acumulacao: {
      capital_inicial_brl: 10000,
      aporte_mensal_brl: 3000,
      total_aportado_brl: 16000,
      total_investido_brl: 12000,
      caixa_final_brl: 4000,
      valor_posicao_brl: 15000,
      patrimonio_final_brl: 19000,
      valorizacao_brl: 3000,
      valorizacao_percentual: 18.75,
      compras: 2,
      moeda_cotacao: "BRL",
      ultimas_compras: [{
        data: "2023-12-01", valor_brl: 10000,
        preco_cotacao: 100, unidades: 100
      }],
      datas_compras: ["2023-12-01"],
      serie_patrimonio: [
        { data: "2023-12-01", aportado_brl: 10000, patrimonio_brl: 10000 },
        { data: "2023-12-31", aportado_brl: 16000, patrimonio_brl: 19000 }
      ]
    }
  },
  graficos: {
    precos: [
      { data: "2023-12-01", valor: 100, compra: true },
      { data: "2023-12-31", valor: 110, compra: false }
    ],
    patrimonio: [
      { data: "2023-12-01", aportado_brl: 10000, patrimonio_brl: 10000 },
      { data: "2023-12-31", aportado_brl: 16000, patrimonio_brl: 19000 }
    ]
  }
};

test("renderiza botões sem executar o backtest automaticamente", () => {
  const html = contexto.renderizarBacktest(config, "acoes_b3");
  assert.match(html, /data-backtest-id="perfil_teste"/);
  assert.match(html, /Testar estratégia/);
  assert.doesNotMatch(html, /R\$ 19\.000,00/);
  assert.match(contexto.renderizarBacktest({
    estrategias: [{ ...perfil, ativa: false }]
  }, "acoes_b3"), /Não há estratégias ativas/);
});

test("só executa a estratégia selecionada após o clique e apresenta o resultado", async () => {
  let executar = 0;
  let aoClicar;
  const status = { textContent: "" };
  const saida = { innerHTML: "" };
  const painelAgente = { innerHTML: "" };
  saida.querySelector = seletor => seletor === "[data-backtest-agente]" ? painelAgente : null;
  const cartao = {
    scrollado: false,
    scrollIntoView() { this.scrollado = true; },
    querySelector: seletor => seletor === "[data-backtest-status]" ? status : saida
  };
  const botao = {
    dataset: { backtestId: perfil.id },
    disabled: false,
    closest: seletor => seletor === ".backtest-perfil" ? cartao : null
  };
  const container = {
    addEventListener: (evento, callback) => {
      assert.equal(evento, "click");
      aoClicar = callback;
    }
  };
  contexto.Backtest = {
    executarAtivo: async (fonte, ticker, selecionado) => {
      executar += 1;
      assert.equal(fonte, "acoes_b3");
      assert.equal(ticker, "TEST");
      assert.equal(selecionado.id, perfil.id);
      return resultado;
    }
  };

  contexto.iniciarBacktestAtivo(container, "acoes_b3", "TEST", config, {
    Agente_Analise: JSON.stringify({
      decisao: "revisao_manual",
      resumo: "Valide fundamentos e risco.",
      bloqueios: [],
      alertas: ["Volatilidade elevada."]
    })
  }, {
    carregarAgente: async () => ({
      licoes: [{
        titulo: "Backtests são probabilísticos",
        resumo: "O passado não garante o futuro.",
        aplicacao: "Validar fora da amostra."
      }]
    })
  });
  assert.equal(executar, 0);
  await aoClicar({
    target: { closest: seletor => seletor === "button[data-backtest-id]" ? botao : null }
  });
  assert.equal(executar, 1);
  assert.equal(status.textContent, "Backtest e análise do agente concluídos.");
  assert.match(saida.innerHTML, /R\$ 19\.000,00/);
  assert.match(saida.innerHTML, /18,75%/);
  assert.match(saida.innerHTML, /Condições da estratégia no último candle/);
  assert.match(saida.innerHTML, /<details class="resultado-estrategia" open>/);
  assert.match(saida.innerHTML, /<svg/);
  assert.match(saida.innerHTML, /Compra simulada/);
  assert.match(painelAgente.innerHTML, /Backtests são probabilísticos/);
  assert.match(painelAgente.innerHTML, /revisão manual/i);
  assert.equal(cartao.scrollado, true);
  assert.equal(botao.disabled, false);
});

test("gráficos e análise do agente avisam quando o histórico não tem operações", () => {
  const semSinais = JSON.parse(JSON.stringify(resultado));
  semSinais.resultado.sinais = 0;
  const analise = contexto.renderizarAnaliseAgente(semSinais, {
    Status: "Dados desatualizados"
  }, { licoes: [] });
  assert.match(analise, /Nenhum sinal de entrada/);
  assert.match(analise, /desatualizada/);
});
