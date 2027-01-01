const assert = require("node:assert/strict");
const test = require("node:test");
const Backtest = require("./backtest.js");

const perfil = {
  id: "teste",
  revisao: "1",
  nome: "Teste",
  etapas: [{
    nome: "RSI",
    regra: {
      tipo: "RSI", periodo: 3, tempo: "1d", candle: "fechado",
      operador: "gte", valor: 50
    }
  }]
};
const config = {
  geral: { k_suavizacao: 3, d_suavizacao: 3 },
  sinais_entrada: { divergencia_rsi: {} },
  simulacao_acumulacao: { capital_inicial_brl: 10000, aporte_mensal_brl: 0 }
};

function criarHistorico(quantidade, ticker = "TEST") {
  const dados = [];
  const inicio = new Date("2020-01-01T00:00:00Z");
  for (let indice = 0; indice < quantidade; indice += 1) {
    const dia = new Date(inicio);
    dia.setUTCDate(dia.getUTCDate() + indice);
    const preco = 100 + indice;
    dados.push({
      data: dia.toISOString().slice(0, 10),
      open: preco,
      close: preco,
      cambio_abertura: 1,
      cambio_fechamento: 1
    });
  }
  return { versao: 1, fonte: "acoes_b3", ticker, dados };
}

test("RSI e StochRSI mantêm a escala e a inicialização do monitor", () => {
  const rsi = Backtest.rsi([1, 2, 3, 4, 5], 3);
  assert.deepEqual(rsi.slice(0, 2), [null, null]);
  assert.deepEqual(rsi.slice(2), [100, 100, 100]);
  const stoch = Backtest.stochRsi([null, 10, 20, 30, 20], 3, 1, 1);
  assert.equal(stoch.k[2], 100);
  assert.equal(stoch.k[3], 100);
  assert.equal(stoch.k[4], 0);
  const suavizado = Backtest.stochRsi([null, 10, 20, 30, 20], 3, 3, 3);
  assert.equal(suavizado.k[2], 100);
  assert.equal(suavizado.k[4], 200 / 3);
  assert.ok(Math.abs(suavizado.d[4] - 800 / 9) < 1e-10);
});

test("calcula sinais, horizontes e acumulação sem usar candles futuros", () => {
  const historico = criarHistorico(50);
  const backtest = new Backtest(historico, perfil, config).executar();
  assert.equal(backtest.periodos, 50);
  assert.equal(backtest.resultado.sinais, 1);
  assert.equal(backtest.resultado.dias_avaliaveis, 48);
  assert.equal(backtest.resultado.horizontes["20"].amostra, 1);
  assert.ok(backtest.resultado.horizontes["20"].retorno_medio > 0);
  assert.equal(backtest.resultado.horizontes["60"].amostra, 0);
  assert.equal(backtest.resultado.acumulacao.compras, 1);
  assert.equal(backtest.resultado.acumulacao.unidades, 97);
  assert.equal(backtest.resultado.compra_atual, true);
  assert.equal(backtest.resultado.etapas_atuais[0].resultado.valor_atual, 100);
  assert.equal(backtest.graficos.precos.length, 50);
  assert.equal(backtest.graficos.precos[2].gatilho, true);
  assert.equal(backtest.graficos.precos[49].gatilho, true);
  assert.equal(backtest.graficos.precos[1].gatilho, false);
  assert.equal(backtest.graficos.precos[3].compra, true);
  assert.equal(backtest.graficos.patrimonio.length, 50);
  assert.equal(backtest.graficos.patrimonio[backtest.graficos.patrimonio.length - 1].patrimonio_brl,
    backtest.resultado.acumulacao.patrimonio_final_brl);
});

test("registra todos os gatilhos, mesmo sem caixa ou candle seguinte", () => {
  const historico = criarHistorico(8);
  const motor = new Backtest(historico, perfil, {
    ...config,
    simulacao_acumulacao: { capital_inicial_brl: 100, aporte_mensal_brl: 0 }
  });
  const estados = [false, true, true, false, true, false, false, true];
  motor.avaliar = indice => ({ compra: estados[indice], avaliavel: true, etapas: [] });
  const backtest = motor.executar();
  assert.equal(backtest.resultado.sinais, 3);
  assert.equal(backtest.resultado.acumulacao.compras, 0);
  assert.deepEqual(backtest.graficos.precos.map(item => item.gatilho), estados);
  assert.equal(backtest.graficos.precos.filter(item => item.compra).length, 0);
});

test("capital e aporte informados alteram a simulação de acumulação", () => {
  const historico = criarHistorico(50);
  const simular = (capital, aporte) => new Backtest(historico, perfil, {
    ...config,
    simulacao_acumulacao: { capital_inicial_brl: capital, aporte_mensal_brl: aporte }
  }).executar().resultado.acumulacao;
  const semAporte = simular(500, 0);
  const comAporte = simular(1000, 200);
  assert.equal(semAporte.total_aportado_brl, 500);
  assert.equal(comAporte.total_aportado_brl, 1200);
  assert.notEqual(semAporte.patrimonio_final_brl, comAporte.patrimonio_final_brl);
});

test("detecta divergência clássica usando os pivôs recentes da janela", () => {
  const serie = [5, 4, 5, 6, 5, 3, 5, 6, 7]
    .map((close, indice) => ({ data: `2020-01-${String(indice + 1).padStart(2, "0")}`, close }));
  const rsi = [60, 40, 60, 65, 60, 50, 60, 65, 70];
  assert.equal(Backtest.detectarDivergencia(serie, rsi, 8, {
    janela: 9, recencia: 3, ordem: 1, distancia: 3,
    tipos: ["classica"], baixa: false
  }), "Clássica");
});

test("carrega o histórico uma vez e só executa quando chamado para um ativo", async () => {
  const historico = criarHistorico(50, "TEST_BROWSER");
  let chamadas = 0;
  const fetch = async url => {
    chamadas += 1;
    assert.match(url, /historicos_backtest\/b3\/TEST_BROWSER\.json/);
    return { ok: true, json: async () => historico };
  };
  const primeiro = await Backtest.executarAtivo(
    "acoes_b3", "TEST_BROWSER", perfil, config,
    { fetch, baseUrl: "https://example.test/radar/ativo.html", timestamp: 1 }
  );
  const segundo = await Backtest.executarAtivo(
    "acoes_b3", "TEST_BROWSER", perfil, config,
    { fetch, baseUrl: "https://example.test/radar/ativo.html", timestamp: 2 }
  );
  assert.equal(chamadas, 1);
  assert.equal(primeiro.resultado.sinais, segundo.resultado.sinais);
});

test("erro HTTP do histórico não vira resultado de sucesso", async () => {
  await assert.rejects(
    Backtest.executarAtivo(
      "acoes_b3", "MISSING", perfil, config,
      {
        fetch: async () => ({ ok: false, status: 404 }),
        baseUrl: "https://example.test/radar/ativo.html",
        timestamp: 1
      }
    ),
    /Histórico indisponível para MISSING/
  );
});
