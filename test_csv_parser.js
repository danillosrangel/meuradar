const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const contexto = vm.createContext({});
vm.runInContext(fs.readFileSync("app.js", "utf8"), contexto);
const parseCsv = contexto.parseCsvNativo;

test("preserva JSON, vírgulas, aspas e quebras de linha nos campos", () => {
  const detalhes = '{"versao":1,"mensal":["mensal_rsi"]}';
  const csv = `Ativo,Detalhes_Status,Nota\r\nTESTE,"${detalhes.replace(/"/g, '""')}","linha 1,\nlinha ""2"""\r\n`;
  const linhas = parseCsv(csv);
  assert.equal(linhas.length, 1);
  assert.equal(linhas[0].Ativo, "TESTE");
  assert.equal(linhas[0].Detalhes_Status, detalhes);
  assert.equal(linhas[0].Nota, 'linha 1,\nlinha "2"');
  assert.equal(JSON.parse(linhas[0].Detalhes_Status).versao, 1);
});

test("rejeita CSV com campo não encerrado", () => {
  assert.throws(() => parseCsv('Ativo,Nota\nTESTE,"incompleto'), /CSV inválido/);
});

test("formata liquidez, identifica estimativa e rejeita dados antigos", () => {
  const config = {
    classes: { FII: { fonte: "fii_b3", perfil_filtro: "p" }, Cripto: { fonte: "cripto_binance", perfil_filtro: "p" } },
    perfis_filtros: { p: { indicadores_prontos: { Liquidez: { periodo: 2, timeframe: "1wk" } } } },
    indicadores: { prontos: { Liquidez: { periodo: { padrao: 20 }, timeframes: { "1wk": { unidade: "semana" } },
      unidade_por_fonte: { fii_b3: "R$/dia", cripto_binance: "USDT/dia" } } } }
  };
  const linha = { Liquidez: "R$ 1,234,567.89/semana", Parametros_Liquidez: "2:1wk", Versao_Liquidez: "3" };
  assert.equal(contexto.obterLiquidezExibicao(linha, config, "FII").texto, "≈ R$ 1.234.567,89/semana");
  assert.equal(contexto.obterLiquidezExibicao({ ...linha, Liquidez: "USDT 99.50/semana" }, config, "Cripto").texto,
    "USDT 99,50/semana");
  assert.equal(contexto.obterLiquidezExibicao({ ...linha, Versao_Liquidez: "" }, config, "FII").disponivel, false);
  assert.equal(contexto.obterLiquidezExibicao({ ...linha, Parametros_Liquidez: "20:1d" }, config, "FII").disponivel, false);
});

test("formata valor de mercado em moeda local e informa ausência", () => {
  const config = { classes: { FII: { fonte: "fii_b3" }, Cripto: { fonte: "cripto_binance" } } };
  assert.equal(contexto.obterValorMercadoExibicao({ Valor_Mercado: "1234567.89" }, config, "FII").texto,
    "R$ 1.234.567,89");
  assert.equal(contexto.obterValorMercadoExibicao({ Valor_Mercado: "1234567.89" }, config, "Cripto").texto,
    "US$ 1.234.567,89");
  assert.equal(contexto.obterValorMercadoExibicao({}, config, "FII").texto, "—");
});
