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
