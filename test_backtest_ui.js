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
  acumulacao: {
    capital_inicial_brl: 10000, aporte_mensal_brl: 3000, meses_com_aporte: 2,
    moeda_cotacao: "BRL",
    total_aportado_brl: 16000, total_investido_brl: 12000, caixa_final_brl: 4000,
    unidades: 100, valor_posicao_brl: 15000, patrimonio_final_brl: 19000,
    valorizacao_brl: 3000, valorizacao_percentual: 18.75, compras: 2,
    ultimas_compras: [{ data: "2023-12-01", valor_brl: 10000, preco_cotacao: 100, unidades: 100 }]
  }
};
const ativo = { Resultados_Backtest: JSON.stringify({
  versao: 2, inicio: "2020-01-01", fim: "2024-01-01", periodos: 200, resultados: [resultado]
}) };

test("identifica estratégias bloqueadas pelo agente e mostra o motivo", () => {
  const html = contexto.renderizarResultadosEstrategias([{
    id: "p", revisao: "1", nome: "Perfil", compra: false, etapas: [],
    bloqueio_agente: ["Receita em queda combinada com ROE não positivo."]
  }], { estrategias: [perfil] });
  assert.match(html, /⛔ Perfil/);
  assert.match(html, /Bloqueada pelo agente/);
  assert.match(html, /Receita em queda combinada com ROE não positivo/);
});

test("apresenta resultados e valorização da simulação de acumulação", () => {
  const html = renderizar(ativo, { estrategias: [perfil] });
  assert.match(html, /Perfil/);
  assert.match(html, /Simulação de acumulação de patrimônio/);
  assert.match(html, /R\$ 19\.000,00/);
  assert.match(html, /18,75%/);
  assert.match(html, /R\$ 10\.000,00 na cotação 100 BRL/);
  assert.match(html, /20<\/td><td>1<\/td><td>5%/);
});

test("não apresenta resultados de perfis inativos ou revisões antigas", () => {
  assert.match(renderizar(ativo, { estrategias: [{ ...perfil, ativa: false }] }), /Não há estratégias ativas/);
  const html = renderizar(ativo, { estrategias: [{ ...perfil, revisao: "2" }] });
  assert.match(html, /aguardando backtest atualizado/);
  assert.doesNotMatch(html, /R\$ 19\.000,00/);
});

test("backtest legado aguarda a nova simulação sem erro de formato", () => {
  const legado = {
    Resultados_Backtest: JSON.stringify({ versao: 1, resultados: [] })
  };
  assert.match(
    renderizar(legado, { estrategias: [perfil] }),
    /Backtest anterior à simulação de acumulação; aguardando nova varredura/
  );
});
