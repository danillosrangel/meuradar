const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

function ambiente(remoto) {
  const gravacoes = [];
  const contexto = vm.createContext({
    localStorage: { getItem: () => "token", removeItem: () => {} },
    atob: valor => Buffer.from(valor, "base64").toString("binary"),
    btoa: valor => Buffer.from(valor, "binary").toString("base64"),
    fetch: async (_url, opcoes) => {
      if (opcoes.method === "PUT") {
        gravacoes.push(JSON.parse(Buffer.from(JSON.parse(opcoes.body).content, "base64").toString("utf8")));
        return { ok: true };
      }
      return {
        ok: true,
        json: async () => ({ sha: "sha-atual", content: Buffer.from(JSON.stringify(remoto)).toString("base64") })
      };
    }
  });
  vm.runInContext(fs.readFileSync("app.js", "utf8"), contexto);
  return { salvar: contexto.salvarConfigGitHub, gravacoes };
}

test("salvar filtros preserva estratégias alteradas em outra sessão", async () => {
  const base = { classes: { antigo: true }, estrategias: [{ ativa: true }] };
  const remoto = { ...base, estrategias: [{ ativa: false }] };
  const { salvar, gravacoes } = ambiente(remoto);
  const nova = { ...base, classes: { novo: true } };
  assert.equal(await salvar(nova, "teste", { secoes: ["classes"], base }), true);
  assert.deepEqual(gravacoes[0], { classes: { novo: true }, estrategias: [{ ativa: false }] });
});

test("edição concorrente da mesma seção impede gravação", async () => {
  const base = { estrategias: [{ ativa: true }] };
  const { salvar, gravacoes } = ambiente({ estrategias: [] });
  await assert.rejects(salvar(base, "teste", { secoes: ["estrategias"], base }), /outra sessão/);
  assert.equal(gravacoes.length, 0);
});
