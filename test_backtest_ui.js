const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const contexto = vm.createContext({ console });
for (const arquivo of ["estrategias_ui.js", "backtest_ui.js"]) {
  vm.runInContext(fs.readFileSync(arquivo, "utf8"), contexto);
}
const renderizar = contexto.renderizarBacktest;
const perfil = { id: "p", revisao: "1", nome: "Perfil", ativa: true };
const resultado = {
  id: "p", revisao: "1", sinais: 2, dias_avaliaveis: 50,
  horizontes: Object.fromEntries([20, 60, 120].map(periodo =>
    [periodo, { amostra: 1, positivos: 1, retorno_medio: 5 }])),
  operacoes: { saida_disponivel: true, fechadas: 1, positivas: 1, retorno_medio: 3,
    ultimas: [], posicao_aberta: null, ordem_pendente: null }
};
const ativo = { Resultados_Backtest: JSON.stringify({
  versao: 1, inicio: "2020-01-01", fim: "2024-01-01", periodos: 200, resultados: [resultado]
}) };

test("apresenta resultados e a regra de saída escolhida", () => {
  const html = renderizar(ativo, { estrategias: [perfil] });
  assert.match(html, /Perfil/);
  assert.match(html, /K diário cruza abaixo de D e RSI diário cai/);
  assert.match(html, /20<\/td><td>1<\/td><td>5%/);
  assert.match(html, /Operações encerradas: 1/);
});

test("não apresenta resultados de perfis inativos ou revisões antigas", () => {
  assert.match(renderizar(ativo, { estrategias: [{ ...perfil, ativa: false }] }), /Não há estratégias ativas/);
  const html = renderizar(ativo, { estrategias: [{ ...perfil, revisao: "2" }] });
  assert.match(html, /aguardando backtest atualizado/);
  assert.doesNotMatch(html, /Operações encerradas/);
});
