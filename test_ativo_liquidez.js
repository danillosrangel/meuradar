const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

async function renderizar(versao) {
  const elementos = {};
  const config = {
    classes: { FII: { nome: "Fundos", fonte: "fii_b3", perfil_filtro: "p" } },
    perfis_filtros: { p: { indicadores_prontos: {}, indicadores_criados: [] } },
    indicadores: { prontos: { Liquidez: {
      rotulo: "Liquidez média", periodo: { padrao: 20 },
      timeframes: { "1d": { unidade: "dia" } }, unidade_por_fonte: { fii_b3: "R$/dia" }
    } }, criados: {} },
    estrategias: []
  };
  const ativo = {
    Classe: "FII", Ativo: "TEST11", Preco: "10", Liquidez: "R$ 1,234.50/dia",
    Parametros_Liquidez: "20:1d", Versao_Liquidez: versao
  };
  const contexto = vm.createContext({
    console, URLSearchParams, location: { search: "?classe=FII&ativo=TEST11" },
    document: {
      getElementById: id => elementos[id] ||= { appendChild: () => {} },
      createElement: () => ({})
    },
    carregarDadosRadar: async () => ({ config, ativos: [ativo] }),
    lerResultadosEstrategias: () => [],
    escaparEstrategia: String,
    renderizarResultadosEstrategias: () => "",
    renderizarBacktest: () => ""
  });
  vm.runInContext(fs.readFileSync("app.js", "utf8"), contexto);
  contexto.injetarBaseUI = () => {};
  contexto.carregarDadosRadar = async () => ({ config, ativos: [ativo] });
  const script = fs.readFileSync("ativo.html", "utf8")
    .match(/<script>\s*injetarBaseUI\(""\);[\s\S]*?<\/script>/)[0]
    .replace(/^<script>/, "").replace(/<\/script>$/, "");
  vm.runInContext(script, contexto);
  await new Promise(resolve => setImmediate(resolve));
  return elementos.indicadores.innerHTML;
}

test("página do ativo apresenta a liquidez mesmo sem indicador configurado", async () => {
  assert.match(await renderizar("2"), /≈ R\$ 1\.234,50\/dia/);
  assert.match(await renderizar(""), /Aguardando nova varredura/);
});
