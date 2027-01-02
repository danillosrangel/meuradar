const assert = require("node:assert/strict");
const fs = require("node:fs");
const test = require("node:test");
const vm = require("node:vm");

const contexto = vm.createContext({ console });
for (const arquivo of ["estrategias_ui.js", "editor_estrategias.js", "backtest_ui.js"]) {
  vm.runInContext(fs.readFileSync(arquivo, "utf8"), contexto);
}
const perfil = {
  id: "perfil_teste", revisao: "1", nome: "Perfil de teste",
  descricao: "Descrição do perfil", ativa: true,
  etapas: [{
    nome: "RSI", descricao: "Confirma tendência.", exemplo: "RSI acima de 50.",
    regra: { tipo: "RSI", periodo: 14, tempo: "1d", candle: "fechado", operador: "gte", valor: 50 }
  }]
};
const config = {
  estrategias: [perfil],
  simulacao_acumulacao: { capital_inicial_brl: 10000, aporte_mensal_brl: 3000 }
};
const resultado = {
  versao: 4,
  inicio: "2020-01-01",
  fim: "2020-12-31",
  periodos: 200,
  resultado: {
    id: perfil.id,
    revisao: perfil.revisao,
    nome: perfil.nome,
    compra_atual: true,
    etapas_atuais: [{
      ...perfil.etapas[0],
      resultado: { ...perfil.etapas[0].regra, atendida: true, valor_atual: 60 }
    }],
    sinais: 2,
    dias_avaliaveis: 50,
    horizontes: Object.fromEntries([20, 60, 120].map(periodo =>
      [periodo, { amostra: 1, positivos: 1, retorno_medio: 5 }])
    ),
    acumulacao: {
      modo_caixa: "limitado",
      valor_compra_brl: 10000,
      capital_inicial_brl: 10000,
      aporte_mensal_brl: 3000,
      total_aportado_brl: 16000,
      total_investido_brl: 12000,
      caixa_final_brl: 4000,
      valor_posicao_brl: 15000,
      patrimonio_final_brl: 19000,
      valorizacao_brl: 3000,
      valorizacao_percentual: 18.75,
      compras: 2,
      moeda_cotacao: "BRL",
      ultimas_compras: [{
        data: "2023-12-01", valor_brl: 10000,
        preco_cotacao: 100, unidades: 100
      }],
      datas_compras: ["2023-12-01"],
      serie_patrimonio: [
        { data: "2023-12-01", aportado_brl: 10000, patrimonio_brl: 10000 },
        { data: "2023-12-31", aportado_brl: 16000, patrimonio_brl: 19000 }
      ]
    }
  },
  graficos: {
    precos: [
      { data: "2023-12-01", valor: 100, gatilho: true, compra: false },
      { data: "2023-12-31", valor: 110, gatilho: false, compra: true, preco_compra: 105 }
    ],
    patrimonio: [
      { data: "2023-12-01", aportado_brl: 10000, patrimonio_brl: 10000 },
      { data: "2023-12-31", aportado_brl: 16000, patrimonio_brl: 19000 }
    ]
  }
};

test("renderiza botões sem executar o backtest automaticamente", () => {
  const html = contexto.renderizarBacktest(config, "acoes_b3");
  assert.match(html, /data-backtest-id="perfil_teste"/);
  assert.match(html, /data-backtest-capital\s+value="10000"/);
  assert.match(html, /data-backtest-valor\s+value="3000"/);
  assert.match(html, /data-backtest-aporte\s+value="0"/);
  assert.match(html, /<option value="ilimitado">/);
  assert.match(html, /Testar estratégia/);
  assert.doesNotMatch(html, /R\$ 19\.000,00/);
  assert.match(contexto.renderizarBacktest({
    estrategias: [{ ...perfil, ativa: false }]
  }, "acoes_b3"), /Não há estratégias ativas/);
});

test("editor oferece confirmação horária ou no fechamento para cada estratégia", () => {
  const editor = { innerHTML: "" };
  contexto.document = { getElementById: () => editor };
  contexto.iniciarEditorEstrategias({
    estrategias: [{ ...perfil, confirmacao_gatilho: "fechamento" }]
  });
  assert.match(editor.innerHTML, /data-campo="confirmacao_gatilho"/);
  assert.match(editor.innerHTML, /value="fechamento" selected/);
  assert.match(editor.innerHTML, /A cada varredura horária/);
  const html = contexto.renderizarResultadosEstrategias([{
    ...resultado.resultado, compra: true, etapas: resultado.resultado.etapas_atuais,
    data_fechamento: "2027-01-02"
  }], config);
  assert.match(html, /fechamento 02\/01\/2027/);
});

test("só executa a estratégia selecionada após o clique e apresenta o resultado", async () => {
  let executar = 0;
  let aoClicar;
  let aoAlterar;
  const status = { textContent: "" };
  const aviso = { textContent: "", hidden: true };
  const saida = { innerHTML: "" };
  const campoNumero = valor => ({
    value: String(valor),
    get valueAsNumber() { return this.value === "" ? NaN : Number(this.value); },
    set valueAsNumber(valor) { this.value = String(valor); },
    focus() { this.focado = true; }
  });
  const capital = campoNumero(25000);
  const aporte = campoNumero(0);
  const valor = campoNumero(3000);
  const modo = { value: "limitado" };
  const caixa = { hidden: true };
  const dadosSalvos = new Map();
  const armazenamento = {
    getItem: chave => dadosSalvos.get(chave) || null,
    setItem: (chave, valor) => dadosSalvos.set(chave, valor)
  };
  saida.querySelector = () => null;
  saida.querySelectorAll = () => [];
  const cartao = {
    scrollado: false,
    scrollIntoView() { this.scrollado = true; },
    querySelector: seletor => ({
      "[data-backtest-status]": status,
      "[data-backtest-aviso]": aviso,
      "[data-backtest-resultado]": saida,
      "[data-backtest-capital]": capital,
      "[data-backtest-aporte]": aporte,
      "[data-backtest-valor]": valor,
      "[data-backtest-modo]": modo,
      "[data-backtest-caixa]": caixa
    })[seletor]
  };
  const botao = {
    dataset: { backtestId: perfil.id },
    disabled: false,
    closest: seletor => seletor === ".backtest-perfil" ? cartao : null
  };
  const container = {
    querySelectorAll: () => [botao],
    addEventListener: (evento, callback) => {
      if (evento === "click") aoClicar = callback;
      if (evento === "input") aoAlterar = callback;
    }
  };
  contexto.Backtest = {
    executarAtivo: async (fonte, ticker, selecionado, configuracao) => {
      executar += 1;
      assert.equal(fonte, "acoes_b3");
      assert.equal(ticker, "TEST");
      assert.equal(selecionado.id, perfil.id);
      assert.equal(configuracao.simulacao_acumulacao.capital_inicial_brl, capital.valueAsNumber);
      assert.equal(configuracao.simulacao_acumulacao.aporte_mensal_brl, aporte.valueAsNumber);
      assert.equal(configuracao.simulacao_acumulacao.valor_compra_brl, valor.valueAsNumber);
      assert.equal(configuracao.simulacao_acumulacao.modo_caixa, "limitado");
      return resultado;
    }
  };

  contexto.iniciarBacktestAtivo(container, "acoes_b3", "TEST", config, {}, { armazenamento });
  assert.equal(executar, 0);
  await aoClicar({
    target: { closest: seletor => seletor === "button[data-backtest-id]" ? botao : null }
  });
  assert.equal(executar, 1);
  assert.match(status.textContent, /^Backtest concluído\. Dados até /);
  assert.match(saida.innerHTML, /R\$ 19\.000,00/);
  assert.match(saida.innerHTML, /18,75%/);
  assert.match(saida.innerHTML, /Condições da estratégia no último candle/);
  assert.match(saida.innerHTML, /<details class="etapa-backtest">/);
  assert.match(saida.innerHTML, /<svg/);
  assert.match(saida.innerHTML, /Compra simulada/);
  assert.doesNotMatch(saida.innerHTML, /agente|Cruzamentos registrados/i);
  assert.equal(cartao.scrollado, true);
  assert.equal(botao.disabled, false);
  assert.equal(config.simulacao_acumulacao.capital_inicial_brl, 10000);
  assert.equal(config.simulacao_acumulacao.aporte_mensal_brl, 3000);
  assert.equal(dadosSalvos.size, 1);
  assert.equal(botao.textContent, "Atualizar teste");
  assert.equal(aviso.hidden, true);
  valor.valueAsNumber = 4000;
  aoAlterar({ target: { matches: seletor => seletor.includes("[data-backtest-valor]"), closest: () => cartao } });
  assert.match(aviso.textContent, /resultado exibido ainda usa os parâmetros anteriores/i);
  assert.equal(aviso.hidden, false);
  assert.equal(executar, 1);
  valor.valueAsNumber = 3000;
  aoAlterar({ target: { matches: seletor => seletor.includes("[data-backtest-valor]"), closest: () => cartao } });
  assert.equal(aviso.hidden, true);

  saida.innerHTML = "";
  contexto.iniciarBacktestAtivo(container, "acoes_b3", "TEST", config, {}, { armazenamento });
  assert.equal(executar, 1);
  assert.match(saida.innerHTML, /R\$ 19\.000,00/);
  assert.match(status.textContent, /Resultado salvo em/);
  assert.equal(caixa.hidden, false);

  const chave = [...dadosSalvos.keys()][0];
  const anterior = JSON.parse(dadosSalvos.get(chave));
  anterior.backtest.versao = 3;
  anterior.backtest.graficos.precos[0].etapas_gatilho = [{ nome: "Mensal", atendida: true }];
  dadosSalvos.set(chave, JSON.stringify(anterior));
  contexto.iniciarBacktestAtivo(container, "acoes_b3", "TEST", config, {}, { armazenamento });
  assert.equal(executar, 1);
  assert.match(status.textContent, /Atualize o teste para mapear as liberações/);
  assert.match(saida.innerHTML, /Atualize o teste para ver os valores históricos/);

  capital.valueAsNumber = NaN;
  await aoClicar({ target: { closest: () => botao } });
  assert.equal(executar, 1);
  assert.match(status.textContent, /capital inicial igual ou maior que zero/);
  assert.equal(capital.focado, true);
  assert.match(saida.innerHTML, /R\$ 19\.000,00/);

  capital.valueAsNumber = 100;
  aporte.valueAsNumber = -1;
  await aoClicar({ target: { closest: () => botao } });
  assert.equal(executar, 1);
  assert.match(status.textContent, /aporte mensal igual ou maior que zero/);
  assert.equal(aporte.focado, true);

  aporte.valueAsNumber = 50;
  assert.equal(executar, 1);
});

test("mantém o resultado e as entradas do cenário executado quando os campos mudam durante o cálculo", async () => {
  const dadosSalvos = new Map();
  const campo = valor => ({ value: String(valor), get valueAsNumber() { return Number(this.value); } });
  const valor = campo(3000);
  const capital = campo(10000);
  const aporte = campo(0);
  const modo = { value: "limitado" };
  const aviso = { hidden: true, textContent: "" };
  const status = { textContent: "" };
  const saida = { innerHTML: "", querySelector: () => null, querySelectorAll: () => [] };
  const cartao = { querySelector: seletor => ({
    "[data-backtest-status]": status, "[data-backtest-aviso]": aviso,
    "[data-backtest-resultado]": saida, "[data-backtest-valor]": valor,
    "[data-backtest-capital]": capital, "[data-backtest-aporte]": aporte,
    "[data-backtest-modo]": modo, "[data-backtest-caixa]": { hidden: false }
  })[seletor] };
  const botao = { dataset: { backtestId: perfil.id }, closest: () => cartao };
  const eventos = {};
  const container = {
    querySelectorAll: () => [botao],
    addEventListener: (nome, callback) => { eventos[nome] = callback; }
  };
  let concluir;
  contexto.Backtest = { executarAtivo: () => new Promise(resolve => { concluir = resolve; }) };
  contexto.iniciarBacktestAtivo(container, "acoes_b3", "TEST", config, {}, {
    armazenamento: {
      getItem: chave => dadosSalvos.get(chave) || null,
      setItem: (chave, texto) => dadosSalvos.set(chave, texto)
    }
  });
  const pendente = eventos.click({ target: { closest: () => botao } });
  valor.value = "4000";
  capital.value = "25000";
  eventos.input({ target: { matches: seletor => seletor.includes("[data-backtest-valor]"), closest: () => cartao } });
  concluir(resultado);
  await pendente;
  assert.equal(aviso.hidden, false);
  const salvo = JSON.parse([...dadosSalvos.values()][0]);
  assert.equal(salvo.parametros.valor_compra_brl, 3000);
  assert.equal(salvo.parametros.capital_inicial_brl, 10000);
  assert.equal(salvo.entradas.capital, "10000");

  let chamada;
  contexto.Backtest = { executarAtivo: async (...args) => { chamada = args; return resultado; } };
  const configNovo = { ...config, geral: { ...config.geral, k_suavizacao: 5 } };
  contexto.iniciarBacktestAtivo(container, "acoes_b3", "TEST", config, {}, {
    armazenamento: { getItem: () => null, setItem: () => {} },
    atualizarDados: async () => ({ config: configNovo, ativo: {}, baseUrl: "https://publicado.test/", aviso: "" })
  });
  await eventos.click({ target: { closest: () => botao } });
  assert.equal(chamada[3].geral.k_suavizacao, 5);
  assert.equal(chamada[4].baseUrl, "https://publicado.test/");
});

test("explica o resultado sem compras para sinais ausentes ou recursos insuficientes", () => {
  const dados = JSON.parse(JSON.stringify(resultado));
  dados.resultado.sinais = 0;
  dados.resultado.acumulacao.compras = 0;
  dados.resultado.acumulacao.detalhes_compras = [];
  dados.resultado.acumulacao.modo_caixa = "ilimitado";
  let html = contexto.renderizarResultadoBacktest(dados, perfil, config, {});
  assert.match(html, /Nenhum sinal confirmou todos os pré-requisitos/);
  assert.match(html, /Sem compras, não há aportes nem patrimônio acumulado no caixa ilimitado/);
  dados.resultado.acumulacao.modo_caixa = "limitado";
  html = contexto.renderizarResultadoBacktest(dados, perfil, config, {});
  assert.match(html, /capital inicial e os aportes mensais permanecem em caixa/);
  dados.resultado.sinais = 1;
  html = contexto.renderizarResultadoBacktest(dados, perfil, config, {});
  assert.match(html, /Houve sinais confirmados, mas nenhuma compra foi executada/);
});

test("gráfico com patrimônio constante mostra apenas o valor real no eixo", () => {
  const html = contexto.renderizarGraficoSvg("Patrimônio", ["Patrimônio"], [[0, 0]], [],
    ["a", "b"], ["#fff"], valor => `R$ ${valor}`, [0, 1]);
  const rotulos = [...html.matchAll(/class="grafico-eixo">([^<]+)<\/text>/g)].map(item => item[1]);
  assert.deepEqual(rotulos, ["R$ 0", "a", "b"]);
  const dados = JSON.parse(JSON.stringify(resultado));
  dados.graficos.patrimonio.forEach(item => { item.patrimonio_brl = item.aportado_brl; });
  const graficos = contexto.renderizarGraficosBacktest(dados);
  assert.match(graficos, /As linhas do patrimônio e do total aportado coincidem/);
  assert.match(graficos, /stroke-dasharray="6 4"/);
  dados.graficos.patrimonio[0].patrimonio_brl += 1;
  assert.doesNotMatch(contexto.renderizarGraficosBacktest(dados), /As linhas do patrimônio e do total aportado coincidem/);
});

test("eixo marca viradas de mês e usa datas completas em períodos curtos", () => {
  const rotulos = datas => [...contexto.renderizarEixoDatas(datas, indice => indice, 0, 10)
    .matchAll(/>([^<]+)<\/text>/g)].map(item => item[1]);
  assert.deepEqual(rotulos(["2023-12-01", "2023-12-31"]), ["01/12/2023", "31/12/2023"]);
  const cincoAnos = Array.from({ length: 60 }, (_, indice) =>
    `${2022 + Math.floor(indice / 12)}-${String(indice % 12 + 1).padStart(2, "0")}-03`);
  assert.deepEqual(rotulos(cincoAnos).slice(0, 3), ["jul/22", "jan/23", "jul/23"]);
});

test("desenha os indicadores por tempo gráfico, com o semanal visível", () => {
  const dados = JSON.parse(JSON.stringify(resultado));
  assert.match(contexto.renderizarGraficosBacktest(dados), /Execute o teste novamente para ver os indicadores/);
  const serie = (tempo, extra) => ({
    tempo, periodo: 14, candle: "fechado", rsi: null, k: null, d: null,
    limites_rsi: [], limites_srsi: [], ...extra
  });
  const valores = dados.graficos.precos.map(() => 40);
  dados.graficos.indicadores = [
    serie("1d", { rsi: valores, limites_rsi: [30, 65] }),
    serie("1wk", { k: valores, d: valores, limites_srsi: [45] }),
    serie("1mo", { rsi: valores.map(() => null) })
  ];
  const html = contexto.renderizarGraficosBacktest(dados);
  assert.ok(html.indexOf(">Mensal</button>") < html.indexOf(">Semanal</button>"));
  assert.ok(html.indexOf(">Semanal</button>") < html.indexOf(">Diário</button>"));
  assert.match(html, /<div data-indicadores="1wk">/);
  assert.match(html, /<div data-indicadores="1d" hidden>/);
  assert.match(html, /K: 40 · D: 40/);
  assert.match(html, /RSI 14: histórico insuficiente/);

  dados.graficos.precos.forEach(item => Object.assign(item, { gatilho: null, compra: false }));
  dados.graficos.precos[0].gatilho = 10;
  const comSinal = contexto.renderizarGraficosBacktest(dados);
  // um ponto em cada linha desenhada: K, D e RSI diário
  assert.equal(comSinal.match(/class="grafico-ponto-gatilho"/g).length, 3);
  assert.match(comSinal, /class="grafico-marca-gatilho"/);
  assert.match(comSinal, /D: 40 · Sinal confirmado<\/title>/);
});

test("mostra valores atuais e cruzamentos do StochRSI, ignorando empates", () => {
  const precos = ["01", "02", "03", "04", "05"].map(dia => ({ data: `2024-01-${dia}` }));
  const html = contexto.renderizarIndicadoresBacktest([{
    tempo: "1wk", periodo: 14, candle: "fechado", rsi: [40, 41, 42, 43, 44.5],
    k: [10, 30, 20, 15, 35], d: [20, 20, 20, 25, 25], limites_rsi: [], limites_srsi: []
  }], precos, [0, 4]);
  assert.match(html, /Atual em 05\/01\/2024: RSI <b>44,5<\/b>/);
  assert.match(html, /K <b>35<\/b> · D <b>25<\/b> · K acima do D/);
  assert.match(html, /semanal de K para cima do D: 05\/01\/2024/);
  assert.match(html, /semanal de K para baixo do D: 04\/01\/2024/);
  assert.equal(html.match(/class="grafico-cruzamento-cima"/g).length, 2);
  assert.equal(html.match(/class="grafico-cruzamento-baixo"/g).length, 1);
  assert.match(html, /04\/01\/2024 · K: 15 · D: 25 · StochRSI semanal: K cruzou D para baixo/);
});

test("mostra condições compactas com detalhes de grupos no mouse e na expansão", () => {
  const etapas = [{
    nome: "Filtro <teste>",
    descricao: "Descrição do filtro",
    exemplo: "Exemplo seguro",
    resultado: {
      tipo: "grupo", modo: "e", atendida: false,
      condicoes: [{ ...perfil.etapas[0].regra, atendida: false, valor_atual: 40 }]
    }
  }, resultado.resultado.etapas_atuais[0]];
  const html = contexto.renderizarEtapasBacktest(etapas);
  assert.match(html, /title="Descrição do filtro\nExemplo: Exemplo seguro\nNão atendida: Todas as condições\nNão atendida: RSI/);
  assert.match(html, /Filtro &lt;teste&gt;/);
  assert.match(html, /RSI \(gatilho\)/);
  assert.match(html, /<ul><li>❌ Todas as condições/);
});

test("preserva todos os gatilhos e compras na amostragem e suas posições no tempo", () => {
  const precos = Array.from({ length: 1000 }, (_, indice) => ({
    data: `dia-${indice}`, valor: 100, gatilho: indice === 1 || indice === 999,
    liberacoes: indice === 3 ? [0] : [], compra: indice === 2, preco_compra: indice === 2 ? 110 : null
  }));
  const patrimonio = precos.map(item => ({
    data: item.data, patrimonio_brl: 100, aportado_brl: 100
  }));
  const cadeia = [{ nome: "Mensal", dias: 1 }, { nome: "Diário", dias: 0 }];
  const html = contexto.renderizarGraficosBacktest({ resultado: { cadeia }, graficos: { precos, patrimonio } });
  assert.equal((html.match(/class="grafico-gatilho"/g) || []).length, 2);
  assert.equal((html.match(/class="grafico-compra"/g) || []).length, 1);
  assert.equal((html.match(/class="grafico-liberacao"/g) || []).length, 1);
  assert.match(html, /<g data-nivel="0"><line [^>]*class="grafico-marca-liberacao"/);
  assert.match(html, /Mensal · 1<\/span><time datetime="dia-3">/);
  assert.match(html, /Diário \(sinal de compra\) · 2<\/span>/);
  assert.match(html, /Trava em Diário/);
  assert.match(html, /Sinal confirmado · dia-1/);
  assert.match(html, /Sinal confirmado · dia-999/);
  assert.match(html, /Compra · dia-2/);
  assert.match(html, /Liberação: Mensal · dia-3/);
  assert.match(html, /<path d="M [^ ]+ 22 l -7 -12 h 14 Z" class="grafico-compra"/);
  const posicao = Number(html.match(/<circle cx="([^"]+)"[^>]*aria-label="Sinal confirmado · dia-1/)[1]);
  assert.ok(Math.abs(posicao - (78 + 664 / 999)) < 1e-9);
});

test("dica de compra inclui valor investido e rentabilidade individual", () => {
  const dados = JSON.parse(JSON.stringify(resultado));
  dados.graficos.precos[1].detalhes_compra = {
    preco_cotacao: 105, valor_brl: 1050, unidades: 10,
    rentabilidade_brl: 100, rentabilidade_percentual: 9.5238
  };
  const html = contexto.renderizarGraficosBacktest(dados);
  assert.match(html, /Investido: R\$ 1\.050,00/);
  assert.match(html, /Retorno até 31\/12\/2020: R\$ 100,00/);
  assert.match(html, /tabindex="0" role="button" aria-haspopup="dialog" data-dica=/);
});

test("gatilhos e compras mostram os pré-requisitos históricos, inclusive grupos e dados indisponíveis", () => {
  const dados = JSON.parse(JSON.stringify(resultado));
  const etapas = [
    { nome: "Diário", atendida: true, resultado: {
      tipo: "RSI", periodo: 14, tempo: "1d", candle: "atual",
      operador: "gte", valor: 50, valor_atual: 60, atendida: true
    } },
    { nome: "Mensal", atendida: null, resultado: {
      tipo: "RSI", periodo: 14, tempo: "1mo", candle: "fechado",
      operador: "gte", valor: 45, valor_atual: null, atendida: null
    } },
    { nome: "Semanal", atendida: false, resultado: {
      tipo: "grupo", modo: "ou", atendida: false, condicoes: [{
        tipo: "RSI", periodo: 14, tempo: "1wk", candle: "fechado",
        operador: "lte", valor: 55, valor_atual: 62.4, atendida: false
      }]
    } }
  ];
  dados.graficos.precos[0].liberacoes = [0];
  dados.resultado.cadeia = [{ nome: "Mensal", dias: 1 }, { nome: "Semanal", dias: 0 }];
  dados.graficos.precos[0].gatilho = false;
  dados.graficos.precos[0].etapas_gatilho = etapas;
  dados.graficos.precos[1].gatilho = true;
  dados.graficos.precos[1].etapas_gatilho = etapas;
  dados.graficos.precos[1].detalhes_compra = {
    preco_cotacao: 105, valor_brl: 1050, unidades: 10,
    rentabilidade_brl: 100, rentabilidade_percentual: 9.5
  };
  const html = contexto.renderizarGraficosBacktest(dados);
  for (const classe of ["grafico-liberacao", "grafico-gatilho", "grafico-compra"]) {
    const marcador = html.match(new RegExp(`class="${classe}"[^>]*`))[0];
    const resumo = marcador.match(/data-dica="([^"]*)"/)[1];
    const detalhes = marcador.match(/data-detalhes="([^"]*)"/)[1];
    assert.ok(resumo.indexOf("Mensal") < resumo.indexOf("Semanal"));
    assert.ok(resumo.indexOf("Semanal") < resumo.indexOf("Diário"));
    assert.match(resumo, /Indisponível/);
    // Mensal indisponível bloqueia os tempos menores, mesmo o diário atendido.
    assert.equal((resumo.match(/Aguarda/g) || []).length, 2);
    assert.doesNotMatch(resumo, /Atendida|Não atendida/);
    assert.match(detalhes, /Aguarda Mensal/);
    assert.doesNotMatch(resumo, /valor:/);
    assert.match(detalhes, /RSI 14 mensal.*valor: indisponível/);
    assert.match(detalhes, /Qualquer condição/);
    assert.match(detalhes, /RSI 14 semanal.*valor: 62,4/);
    assert.match(detalhes, /RSI 14 diário.*valor: 60/);
  }
});

test("ordena etapas de tempos mistos sem modificar a árvore e protege os nomes no HTML", () => {
  const dados = JSON.parse(JSON.stringify(resultado));
  dados.graficos.precos[0].etapas_gatilho = [
    { nome: "Diário", atendida: true, resultado: { ...perfil.etapas[0].regra, atendida: true } },
    { nome: "<img src=x>", atendida: false, resultado: {
      tipo: "grupo", modo: "e", atendida: false, condicoes: [
        { ...perfil.etapas[0].regra, atendida: true },
        { ...perfil.etapas[0].regra, tempo: "1mo", atendida: false }
      ]
    } }
  ];
  const html = contexto.renderizarGraficosBacktest(dados);
  const marcador = html.match(/class="grafico-gatilho"[^>]*/)[0];
  const resumo = marcador.match(/data-dica="([^"]*)"/)[1];
  assert.ok(resumo.indexOf("&amp;lt;img") < resumo.indexOf("Diário"));
  assert.match(resumo, /Mensal · Diário/);
  assert.doesNotMatch(html, /<img src=x>/);
  assert.match(marcador, /Todas as condições/);
});

test("abre detalhes por clique ou teclado e fecha com Escape", () => {
  const eventos = {};
  const conteudo = { innerHTML: "" };
  const dica = { hidden: true };
  const dialogo = {
    open: false, querySelector: () => conteudo,
    showModal() { this.open = true; },
    close() { this.open = false; }
  };
  const figura = {
    querySelector: seletor => seletor === ".grafico-dica" ? dica : dialogo,
    addEventListener: (tipo, callback) => { eventos[tipo] = callback; }
  };
  contexto.instalarDicasGrafico({ querySelectorAll: () => [figura] });
  const ponto = { dataset: { detalhes: "<p>Detalhes históricos</p>" }, closest: seletor => seletor === "[data-detalhes]" ? ponto : null };
  eventos.click({ target: ponto });
  assert.equal(dialogo.open, true);
  assert.equal(conteudo.innerHTML, "<p>Detalhes históricos</p>");
  let prevenido = false;
  eventos.keydown({ key: "Escape", target: ponto, preventDefault() { prevenido = true; } });
  assert.equal(dialogo.open, false);
  assert.equal(prevenido, true);
  eventos.keydown({ key: "Enter", target: ponto, preventDefault() {} });
  assert.equal(dialogo.open, true);
  eventos.keydown({ key: "Escape", target: ponto, preventDefault() {} });
  eventos.keydown({ key: " ", target: ponto, preventDefault() {} });
  assert.equal(dialogo.open, true);
});

test("StochRSI leva à edição da etapa do mesmo tempo gráfico", () => {
  const estrategia = { id: "a b", etapas: [
    { regra: { tipo: "RSI", tempo: "1wk" } },
    { regra: { tipo: "grupo", condicoes: [{ tipo: "SRSI_K", tempo: "1wk" }] } }
  ] };
  assert.equal(contexto.linkEtapaEstocastico(estrategia, "1wk"), "estrategia.html?id=a%20b&etapa=1");
  assert.equal(contexto.linkEtapaEstocastico(estrategia, "1d"), "");
});
