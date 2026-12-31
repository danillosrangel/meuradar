const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

function ambiente(preferencias = {}) {
  const container = { innerHTML: "", querySelector: () => corpo };
  const corpo = { innerHTML: "" };
  class Elemento {
    constructor(coluna) { this.dataset = { sortTable: "FII", sortColumn: coluna }; }
    closest(seletor) { return seletor === "[data-sort-table]" ? this : null; }
  }
  const contexto = vm.createContext({
    console, URLSearchParams, Element: Elemento,
    injetarBaseUI: () => {},
    document: {
      body: { classList: { add: () => {} } },
      getElementById: () => container
    },
    localStorage: {
      getItem: () => JSON.stringify(preferencias),
      setItem: () => {}
    }
  });
  vm.runInContext(fs.readFileSync("app.js", "utf8"), contexto);
  contexto.injetarBaseUI = () => {};
  const html = fs.readFileSync("index.html", "utf8");
  const script = html.match(/<script>\s*injetarBaseUI\("radar"\);[\s\S]*?<\/script>/)[0]
    .replace(/^<script>/, "").replace(/iniciarRadar\(\);\s*<\/script>$/, "");
  vm.runInContext(script, contexto);
  return { contexto, container, corpo, Elemento };
}

function configuracao() {
  return {
    classes: { FII: { nome: "Fundos", fonte: "fii_b3", perfil_filtro: "p" } },
    perfis_filtros: { p: {
      nome: "Perfil",
      indicadores_prontos: {
        Liquidez: { exibir: false, filtro: { ativo: false } },
        ROE: { exibir: false, filtro: { ativo: true, operador: "gte", valor: 5 } },
        Preco: { exibir: true, filtro: { ativo: false } },
        PVP: { exibir: true }
      },
      indicadores_criados: [
        { id: "rsi_1", tipo: "RSI", periodo: 14, timeframe: "1d", exibir: false,
          filtro: { ativo: true, operador: "gte", valor: 5 } },
        { id: "rsi_2", tipo: "RSI", periodo: 14, timeframe: "1d", exibir: true,
          filtro: { ativo: false } }
      ]
    } },
    indicadores: {
      prontos: {
        ROE: { rotulo: "ROE", operadores: ["gte"] },
        Liquidez: {
          rotulo: "Volume financeiro diário",
          unidade_por_fonte: { fii_b3: "R$/dia" }, operadores: ["gte"]
        }
      },
      criados: { RSI: { rotulo: "RSI", timeframes: { "1d": { abreviatura: "D" } } } },
      operadores: { gte: { rotulo: "≥", valores: 1 } }
    },
    fontes_dados: { fii_b3: { rotulo: "FII" } },
    estrategias: []
  };
}

test("tabela exibe liquidez e filtros ativos e preserva navegação e ordenação", () => {
  const { contexto, container, corpo, Elemento } = ambiente({
    FII: { ordenacao: { coluna: "Preco", direcao: "asc" } }
  });
  const config = configuracao();
  const ativos = [
    { Classe: "FII", Ativo: "B", ROE: "10", rsi_1: "20", Preco: "1",
      Liquidez: "R$ 1,000.50/dia", Parametros_Liquidez: "brapi", Versao_Liquidez: "4", Valor_Total: "10000000" },
    { Classe: "FII", Ativo: "A", ROE: "5", rsi_1: "30", Preco: "2",
      Liquidez: "R$ 50.00/dia", Parametros_Liquidez: "brapi", Versao_Liquidez: "4", Valor_Total: "2000000" }
  ];
  contexto.renderizarTabelas(config, ativos);
  const cabecalho = container.innerHTML.match(/<thead>[\s\S]*?<\/thead>/)[0];
  assert.deepEqual([...cabecalho.matchAll(/data-sort-column="([^"]+)"/g)].map(item => item[1]),
    ["Ativo", "Liquidez", "Valor_Total", "ROE", "rsi_1", "Status"]);
  assert.match(cabecalho, /Capitalização de mercado/);
  assert.match(container.innerHTML, /<td>Aguardando varredura das estratégias\.<\/td>/);
  assert.match(container.innerHTML, /≈ R\$ 1\.000,50\/dia/);
  assert.match(container.innerHTML, /R\$ 10\.000\.000,00/);
  assert.match(container.innerHTML, /data-ativo-url="ativo\.html\?classe=FII&amp;ativo=B"/);
  assert.match(container.innerHTML, /<a href="ativo\.html\?classe=FII&amp;ativo=B">B<\/a>/);
  assert.ok(container.innerHTML.indexOf(">B</a>") < container.innerHTML.indexOf(">A</a>"));

  container.onclick({ target: new Elemento("ROE") });
  assert.ok(corpo.innerHTML.indexOf(">A</a>") < corpo.innerHTML.indexOf(">B</a>"));
  assert.match(corpo.innerHTML, /data-ativo-url="ativo\.html\?classe=FII&amp;ativo=A"/);
  container.onclick({ target: new Elemento("Liquidez") });
  assert.ok(corpo.innerHTML.indexOf(">A</a>") < corpo.innerHTML.indexOf(">B</a>"));
  container.onclick({ target: new Elemento("Valor_Total") });
  assert.ok(corpo.innerHTML.indexOf(">A</a>") < corpo.innerHTML.indexOf(">B</a>"));
});

test("sem filtros ativos mantém ativo e liquidez", () => {
  const { contexto } = ambiente();
  const config = configuracao();
  for (const estado of Object.values(config.perfis_filtros.p.indicadores_prontos)) {
    if (estado.filtro) estado.filtro.ativo = false;
  }
  for (const indicador of config.perfis_filtros.p.indicadores_criados) {
    indicador.filtro.ativo = false;
  }
  assert.deepEqual(Array.from(contexto.obterColunasTabela(config, "FII", config.classes.FII)),
    ["Ativo", "Liquidez", "Valor_Total", "Status"]);
  config.perfis_filtros.p.indicadores_prontos.Liquidez.filtro.ativo = true;
  assert.deepEqual(Array.from(contexto.obterColunasTabela(config, "FII", config.classes.FII)),
    ["Ativo", "Liquidez", "Valor_Total", "Status"]);
});

test("cabeçalho do ETF identifica patrimônio líquido", () => {
  const { contexto } = ambiente();
  const config = configuracao();
  config.classes.ETF = { ...config.classes.FII, nome: "ETFs", fonte: "etf_b3" };
  const metadados = contexto.obterMetadadosIndicador(config, "ETF", "Valor_Total");
  assert.equal(metadados.rotulo, "Patrimônio líquido (AUM)");
  assert.match(metadados.descricao, /ETFs Brasil/);
  assert.equal(metadados.numerico, true);
});
