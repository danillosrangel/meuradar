const assert = require("node:assert/strict");
const test = require("node:test");
const { indicadoresGrafico } = require("./grafico_ativo.js");
const config = require("./config_testes.json");

test("gráfico usa os indicadores e tempos das estratégias ativas", () => {
  const regra = (tipo, tempo, periodo) => ({ tipo, tempo, periodo, candle: "atual", operador: "lte", valor: 45 });
  const { studies, tempos, avisos } = indicadoresGrafico({ estrategias: [
    { ativa: true, nome: "A", etapas: [{ nome: "Misto", regra: {
      tipo: "grupo", modo: "ou", condicoes: [regra("RSI", "1d", 7), regra("SRSI_K", "1mo", 21)]
    } }] },
    { ativa: false, nome: "B", etapas: [{ nome: "Fora", regra: regra("RSI", "1wk", 9) }] }
  ] });
  assert.deepEqual(studies, [{ id: "RSI@tv-basicstudies", inputs: { length: 7 } }, { id: "StochasticRSI@tv-basicstudies" }]);
  assert.deepEqual(tempos.map(item => [item.intervalo, item.etapas[0].condicao]), [
    ["M", "RSI 7 ≤ 45 (diário) ou StochRSI K ≤ 45"],
    ["D", "RSI 7 ≤ 45 ou StochRSI K ≤ 45 (mensal)"]
  ]);
  assert.match(avisos[0], /14\/14\/3\/3/);
});

test("a estratégia de referência cobre mensal, semanal e diário sem divergir do StochRSI do widget", () => {
  const { tempos, avisos } = indicadoresGrafico(config);
  assert.deepEqual(tempos.map(item => item.nome), ["Mensal", "Semanal", "Diário"]);
  assert.ok(!avisos.some(aviso => aviso.includes("14/14/3/3")));
});
