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
  simulacao_acumulacao: { modo_caixa: "ilimitado", valor_compra_brl: 10000 }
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

test("K acima do D trava a compra e registra cada cruzamento", () => {
  const regra = { tipo: "SRSI_K", periodo: 3, tempo: "1d", candle: "fechado", operador: "acima_d" };
  const motor = new Backtest(criarHistorico(7), { ...perfil, etapas: [{ nome: "Trava", regra }] }, config);
  const k = [null, 50, 40, 40, 100, 100, 70];
  motor.calcularIndicadores = () => ({ RSI: k, SRSI_K: k, SRSI_D: [null, 45, 45, 40, 50, 100, 80] });

  // No índice 3 e no 5 há empate, que mantém o lado do cruzamento anterior.
  assert.deepEqual(k.map((_, indice) => motor.avaliarRegra(regra, indice).atendida),
    [null, true, false, false, true, true, false]);
  assert.deepEqual([...motor.registrarCruzamentos()], [
    [2, [{ tempo: "1d", direcao: "baixo" }]], [4, [{ tempo: "1d", direcao: "cima" }]],
    [6, [{ tempo: "1d", direcao: "baixo" }]]
  ]);
});

test("cruzamento vindo de baixo exige que K estivesse abaixo do limite", () => {
  const regra = { tipo: "SRSI_K", periodo: 3, tempo: "1d", candle: "fechado", operador: "cruza_acima_de_baixo", valor: 20 };
  const motor = new Backtest(criarHistorico(5), { ...perfil, etapas: [{ nome: "Fundo", regra }] }, config);
  const k = [10, 30, 15, 25, 60];
  motor.calcularIndicadores = () => ({ RSI: k, SRSI_K: k, SRSI_D: [15, 20, 25, 30, 40] });

  // Índice 1 cruza saindo de 10; no 4 o cruzamento parte de 25, acima do limite.
  assert.deepEqual(k.map((_, indice) => motor.avaliarRegra(regra, indice).atendida),
    [null, true, false, false, false]);
});

test("confirmação semanal libera o gatilho somente dentro da validade", () => {
  const regra = tempo => ({ tipo: "RSI", periodo: 3, tempo, candle: "fechado", operador: "gte", valor: 50 });
  const motor = new Backtest(criarHistorico(45), { ...perfil, etapas: [
    { nome: "Mensal", regra: regra("1mo") },
    { nome: "Semanal", regra: regra("1wk"), validade_semanas: 4 }
  ] }, config);
  let mensalDesde = "2020-01-01";
  motor.avaliarRegra = (item, indice) => {
    const { data } = motor.dados[indice];
    const atendida = item.tempo === "1mo" ? data >= mensalDesde : data >= "2020-01-10" && data <= "2020-01-16";
    return { ...item, atendida };
  };
  const compraEm = data => motor.avaliar(motor.dados.findIndex(item => item.data === data)).compra;

  assert.equal(compraEm("2020-02-06"), true);
  assert.equal(compraEm("2020-02-07"), false);
  assert.equal(motor.avaliar(25).etapas[1].resultado.confirmada_em, "2020-01-10");
  mensalDesde = "2020-01-20";
  assert.equal(compraEm("2020-01-24"), false);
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
  assert.equal(backtest.resultado.acumulacao.unidades, 98);
  assert.equal(backtest.resultado.compra_atual, true);
  assert.equal(backtest.resultado.etapas_atuais[0].resultado.valor_atual, 100);
  assert.equal(backtest.graficos.precos.length, 50);
  assert.equal(backtest.graficos.precos[2].gatilho, true);
  assert.equal(backtest.graficos.precos[49].gatilho, false);
  assert.equal(backtest.graficos.precos[1].gatilho, false);
  assert.equal(backtest.graficos.precos[2].compra, true);
  assert.equal(backtest.graficos.precos[2].preco_compra, historico.dados[2].close);
  assert.equal(backtest.graficos.patrimonio.length, 50);
  assert.equal(backtest.graficos.patrimonio[backtest.graficos.patrimonio.length - 1].patrimonio_brl,
    backtest.resultado.acumulacao.patrimonio_final_brl);
});

test("exporta os indicadores de cada tempo com o valor visto pelas regras", () => {
  const regra = (tipo, tempo, extra) => ({ tipo, periodo: 3, tempo, candle: "fechado", ...extra });
  const indicadoresPerfil = { ...perfil, etapas: [
    { nome: "Semana", regra: regra("SRSI_K", "1wk", { operador: "lte", valor: 45 }) },
    { nome: "Dia", regra: { tipo: "grupo", modo: "e", condicoes: [
      regra("RSI", "1d", { operador: "between", min: 30, max: 65 }),
      regra("RSI", "1d", { operador: "sobe", candle: "atual" })
    ] } }
  ] };
  const motor = new Backtest(criarHistorico(50), indicadoresPerfil, config);
  const [semanal, diario, ...resto] = motor.executar().graficos.indicadores;

  assert.equal(resto.length, 0);
  assert.equal(semanal.rsi, null);
  assert.equal(semanal.k.length, 50);
  assert.equal(semanal.d.length, 50);
  assert.deepEqual(semanal.limites_srsi, [45]);
  assert.equal(diario.k, null);
  assert.deepEqual(diario.limites_rsi, [30, 65]);
  assert.deepEqual(diario.rsi.slice(0, 3), [null, null, 100]);
});

test("só mapeia liberações em cadeia: o diário sozinho não aparece", () => {
  const regra = tempo => ({ tipo: "RSI", periodo: 3, tempo, candle: "fechado", operador: "gte", valor: 50 });
  const perfilCadeia = { ...perfil, etapas: ["1d", "1wk", "1mo"].map(tempo => ({ nome: tempo, regra: regra(tempo) })) };
  const motor = new Backtest(criarHistorico(5), perfilCadeia, config);
  // [diário, semanal, mensal] por dia, na ordem configurada (invertida de propósito)
  const dias = [[true, true, false], [true, false, true], [false, true, true], [true, true, true], [true, false, false]];
  motor.avaliar = indice => ({
    compra: dias[indice].every(Boolean),
    avaliavel: true,
    etapas: perfilCadeia.etapas.map((etapa, posicao) => ({ ...etapa, resultado: { ...etapa.regra, atendida: dias[indice][posicao] } }))
  });
  const backtest = motor.executar();
  const precos = backtest.graficos.precos;
  assert.deepEqual(backtest.resultado.cadeia.map(({ nome, dias: total }) => [nome, total]),
    [["1mo", 3], ["1wk", 2], ["1d", 1]]);
  assert.deepEqual(precos.map(item => item.liberacoes), [[], [0], [1], [], []]);
  assert.deepEqual(precos.map(item => item.gatilho), [false, false, false, true, false]);
  assert.deepEqual(precos[0].etapas_gatilho, []);
});

test("guarda as condições semanais e mensais da data de cada gatilho", () => {
  const motor = new Backtest(criarHistorico(3), perfil, config);
  motor.avaliar = indice => {
    const regra = (tempo, valor, atendida) => ({
      tipo: "RSI", periodo: 14, tempo, candle: "fechado",
      operador: "gte", valor: 50, valor_atual: valor, atendida
    });
    const mensal = indice === 0 ? null : indice === 1;
    const semanal = indice !== 0;
    return {
      compra: indice === 1,
      avaliavel: mensal !== null,
      etapas: [
        { nome: "Mensal", resultado: regra("1mo", indice === 0 ? null : 51 + indice, mensal) },
        { nome: "Semanal", resultado: {
          tipo: "grupo", modo: "ou", atendida: semanal,
          condicoes: [regra("1wk", 40 + indice, semanal)]
        } },
        { nome: "Diário", resultado: regra("1d", 60, indice !== 2) }
      ]
    };
  };
  const resultado = motor.executar();
  const precos = JSON.parse(JSON.stringify(resultado.graficos.precos));
  assert.deepEqual(precos[0].etapas_gatilho, []);
  assert.equal(precos[1].gatilho, true);
  assert.equal(precos[1].etapas_gatilho[0].resultado.valor_atual, 52);
  assert.equal(precos[1].etapas_gatilho[1].resultado.condicoes[0].valor_atual, 41);
  assert.equal(resultado.resultado.etapas_atuais[0].resultado.valor_atual, 53);
  assert.deepEqual(precos[2].etapas_gatilho, []);
});

test("registra todos os gatilhos, mesmo sem caixa ou candle seguinte", () => {
  const historico = criarHistorico(8);
  const motor = new Backtest(historico, perfil, {
    ...config,
    simulacao_acumulacao: { modo_caixa: "limitado", valor_compra_brl: 100, capital_inicial_brl: 100, aporte_mensal_brl: 0 }
  });
  const estados = [false, true, true, false, true, false, false, true];
  motor.avaliar = indice => ({ compra: estados[indice], avaliavel: true, etapas: [] });
  const backtest = motor.executar();
  assert.equal(backtest.resultado.sinais, 3);
  assert.equal(backtest.resultado.acumulacao.compras, 0);
  assert.deepEqual(backtest.graficos.precos.map(item => item.gatilho), [false, true, false, false, true, false, false, true]);
  assert.equal(backtest.graficos.precos.filter(item => item.compra).length, 0);
});

test("capital e aporte informados alteram a simulação de acumulação", () => {
  const historico = criarHistorico(50);
  const simular = (capital, aporte) => new Backtest(historico, perfil, {
    ...config,
    simulacao_acumulacao: { modo_caixa: "limitado", valor_compra_brl: 1000, capital_inicial_brl: capital, aporte_mensal_brl: aporte }
  }).executar().resultado.acumulacao;
  const semAporte = simular(500, 0);
  const comAporte = simular(1000, 200);
  assert.equal(semAporte.total_aportado_brl, 500);
  assert.equal(comAporte.total_aportado_brl, 1200);
  assert.notEqual(semAporte.patrimonio_final_brl, comAporte.patrimonio_final_brl);
});

test("compra no fechamento de cada novo gatilho, incluindo o último, e calcula o retorno por compra", () => {
  const historico = criarHistorico(5);
  const motor = new Backtest(historico, perfil, {
    ...config, simulacao_acumulacao: { modo_caixa: "ilimitado", valor_compra_brl: 300 }
  });
  const estados = [true, true, false, false, true];
  motor.avaliar = indice => ({ compra: estados[indice], avaliavel: true, etapas: [] });
  const acumulacao = motor.executar().resultado.acumulacao;
  assert.deepEqual(acumulacao.datas_compras, [historico.dados[0].data, historico.dados[4].data]);
  assert.equal(acumulacao.detalhes_compras[0].valor_brl, 300);
  assert.equal(acumulacao.detalhes_compras[0].rentabilidade_brl, 12);
  assert.equal(acumulacao.detalhes_compras[1].rentabilidade_brl, 0);
  assert.equal(acumulacao.total_investido_brl, 508);
  assert.equal(acumulacao.valorizacao_brl, 12);
});

test("aporte mensal não compra enquanto o mesmo gatilho permanece ativo", () => {
  const historico = criarHistorico(3);
  ["2020-01-31", "2020-02-01", "2020-02-02"].forEach((data, indice) => {
    historico.dados[indice].data = data;
    historico.dados[indice].close = 100;
  });
  const motor = new Backtest(historico, perfil, {
    ...config, simulacao_acumulacao: {
      modo_caixa: "limitado", valor_compra_brl: 100, capital_inicial_brl: 100, aporte_mensal_brl: 200
    }
  });
  motor.avaliar = () => ({ compra: true, avaliavel: true, etapas: [] });
  const acumulacao = motor.executar().resultado.acumulacao;
  assert.equal(acumulacao.compras, 1);
  assert.equal(acumulacao.total_investido_brl, 100);
  assert.equal(acumulacao.caixa_final_brl, 200);
});

test("patrimônio acompanha compras, aportes, caixa e câmbio em cada data", () => {
  const historico = criarHistorico(4);
  historico.fonte = "acoes_sp500";
  ["2020-01-30", "2020-01-31", "2020-02-01", "2020-02-02"].forEach((data, indice) => {
    Object.assign(historico.dados[indice], {
      data, close: 100 + 10 * indice, cambio_abertura: 5, cambio_fechamento: indice < 2 ? 5 : 6
    });
  });
  const motor = new Backtest(historico, perfil, {
    ...config, simulacao_acumulacao: {
      modo_caixa: "limitado", valor_compra_brl: 1000, capital_inicial_brl: 1000, aporte_mensal_brl: 1000
    }
  });
  motor.avaliar = indice => ({ compra: indice === 0 || indice === 2, avaliavel: true, etapas: [] });
  const resultado = motor.executar();
  assert.deepEqual(resultado.graficos.patrimonio.map(item => item.aportado_brl), [1000, 1000, 2000, 2000]);
  assert.deepEqual(resultado.graficos.patrimonio.map(item => item.patrimonio_brl), [1000, 1100, 2560, 2740]);
  assert.equal(resultado.resultado.acumulacao.total_investido_brl, 1600);
  assert.equal(resultado.resultado.acumulacao.caixa_final_brl, 400);
  assert.equal(resultado.resultado.acumulacao.patrimonio_final_brl, 2740);
  assert.equal(resultado.resultado.acumulacao.valorizacao_brl, 740);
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
  const fetch = async (url, opcoes) => {
    chamadas += 1;
    assert.match(url, /historicos_backtest\/b3\/TEST_BROWSER\.json/);
    assert.equal(opcoes.cache, chamadas === 1 ? "default" : "no-cache");
    const dados = JSON.parse(JSON.stringify(historico));
    if (chamadas > 1) dados.dados[dados.dados.length - 1].close = 500;
    return { ok: true, json: async () => dados };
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
  const atualizado = await Backtest.executarAtivo(
    "acoes_b3", "TEST_BROWSER", perfil, config,
    { fetch, baseUrl: "https://example.test/radar/ativo.html", atualizar: true }
  );
  assert.equal(chamadas, 2);
  assert.equal(atualizado.graficos.precos.at(-1).valor, 500);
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
