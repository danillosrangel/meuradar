const test = require("node:test");
const assert = require("node:assert");
const { salvarResultadoTeste, aplicarResultadosTeste } = require("./resultados_teste.js");
const { classificarAtivosEstrategia } = require("./ativos_estrategia.js");

const perfil = { id: "p1", revisao: "r1", nome: "RSIs", ativa: true };
const config = {
  estrategias: [perfil],
  classes: { FII: { fonte: "fii_b3", nome: "FIIs" } },
  sinais_entrada: { rotulos: { compra_mtf: "COMPRA", aguardando_gatilho: "AGUARDA", sem_sinal: "SEM" } }
};
const armazenamento = () => {
  const dados = new Map();
  return { getItem: chave => dados.get(chave) ?? null, setItem: (chave, valor) => dados.set(chave, valor) };
};
const backtest = {
  fim: "2026-12-31",
  resultado: { compra_atual: true, etapas_atuais: [{ nome: "Gatilho", resultado: { atendida: true } }] },
  graficos: { precos: [{ data: "2026-12-29", gatilho: true }, { data: "2026-12-31", gatilho: false }] }
};
const linha = extra => ({
  Classe: "FII", Ativo: "ABCD11", Status: "Dados desatualizados", Resultados_Estrategias: "[]", ...extra
});

test("teste de estratégia atualiza linha desatualizada e a lista por gatilho", () => {
  const local = armazenamento();
  salvarResultadoTeste("fii_b3", "ABCD11", perfil, backtest, local);
  const ativos = aplicarResultadosTeste([linha()], config, local);
  assert.strictEqual(ativos[0].Status, "COMPRA");
  assert.strictEqual(ativos[0].Data_Dados, "2026-12-31");
  const [item] = classificarAtivosEstrategia(ativos, config, perfil);
  assert.strictEqual(item.estado, "compra");
  assert.match(item.gatilho.texto, /2026-12-29/);
});

test("varredura posterior ou estratégia revisada prevalece sobre o teste", () => {
  const local = armazenamento();
  salvarResultadoTeste("fii_b3", "ABCD11", perfil, backtest, local);
  const recente = linha({
    Status: "SEM", Avaliado_Em: "2999-01-01T10:00", Data_Dados: "2026-12-31",
    Resultados_Estrategias: JSON.stringify([{ id: "p1", revisao: "r1", compra: false, etapas: [] }])
  });
  assert.strictEqual(aplicarResultadosTeste([recente], config, local)[0].Status, "SEM");
  const revisado = { ...config, estrategias: [{ ...perfil, revisao: "r2" }] };
  assert.strictEqual(aplicarResultadosTeste([linha()], revisado, local)[0].Status, "Dados desatualizados");
});
