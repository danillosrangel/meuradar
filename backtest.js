"use strict";

const historicosEmCache = new Map();

class Backtest {
  constructor(historico, perfil, config) {
    this.historico = historico;
    this.perfil = perfil;
    this.config = config;
    this.fonte = historico && historico.fonte;
    this.dados = this.validarHistorico(historico);
    this.series = {
      "1d": this.dados.map(item => ({ data: item.data, close: item.close })),
      "1wk": this.agruparSemanas(),
      "1mo": this.agruparMeses()
    };
    this.indicadores = new Map();
    this.divergencias = new Map();
    this.indicadoresDinamicos = new Map();
    this.divergenciaConfig = config?.sinais_entrada?.divergencia_rsi || {};
    this.suavizacao = [
      config?.geral?.k_suavizacao || 3,
      config?.geral?.d_suavizacao || 3
    ];
  }

  static async executarAtivo(fonte, ticker, perfil, config, opcoes = {}) {
    const grupo = {
      acoes_b3: "b3",
      fii_b3: "b3",
      etf_b3: "b3",
      acoes_sp500: "sp500",
      cripto_binance: "cripto"
    }[fonte];
    if (!grupo || typeof ticker !== "string" || !ticker.trim()) {
      throw new Error("Fonte ou ativo inválido para o backtest.");
    }
    const base = opcoes.baseUrl || (
      typeof location !== "undefined" ? location.href : "http://localhost/"
    );
    const caminho = `historicos_backtest/${grupo}/${encodeURIComponent(ticker)}.json`;
    const url = new URL(caminho, base);
    const chaveCache = `${url.origin}${url.pathname}`;
    if (opcoes.atualizar) historicosEmCache.delete(chaveCache);
    let requisicao = historicosEmCache.get(chaveCache);
    if (!requisicao) {
      const buscar = opcoes.fetch || globalThis.fetch;
      if (typeof buscar !== "function") {
        throw new Error("A busca do histórico não está disponível neste navegador.");
      }
      requisicao = buscar(url.href, { cache: opcoes.atualizar ? "no-cache" : "default" }).then(resposta => {
        if (!resposta.ok) {
          throw new Error(`Histórico indisponível para ${ticker} (HTTP ${resposta.status}).`);
        }
        return resposta.json();
      });
      historicosEmCache.set(chaveCache, requisicao);
      requisicao.catch(() => {
        if (historicosEmCache.get(chaveCache) === requisicao) historicosEmCache.delete(chaveCache);
      });
    }
    const historico = await requisicao;
    if (historico.fonte !== fonte || historico.ticker !== ticker) {
      historicosEmCache.delete(chaveCache);
      throw new Error(`O histórico publicado não corresponde ao ativo ${ticker}.`);
    }
    let backtest;
    try {
      backtest = new Backtest(historico, perfil, config);
    } catch (erro) {
      historicosEmCache.delete(chaveCache);
      throw erro;
    }
    return backtest.executar();
  }

  validarHistorico(historico) {
    if (
      !historico || historico.versao !== 1 ||
      !Array.isArray(historico.dados) || !historico.dados.length ||
      !["acoes_b3", "fii_b3", "etf_b3", "acoes_sp500", "cripto_binance"].includes(historico.fonte)
    ) {
      throw new Error("O histórico publicado está ausente ou em formato inválido.");
    }
    if (!this.perfil || !Array.isArray(this.perfil.etapas) || !this.perfil.etapas.length) {
      throw new Error("A estratégia selecionada não contém etapas para avaliar.");
    }
    let dataAnterior = "";
    return historico.dados.map(item => {
      if (
        !item || typeof item.data !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(item.data) ||
        item.data <= dataAnterior
      ) {
        throw new Error("As datas do histórico são inválidas ou estão fora de ordem.");
      }
      dataAnterior = item.data;
      for (const campo of ["open", "close", "cambio_abertura", "cambio_fechamento"]) {
        if (!Number.isFinite(item[campo]) || item[campo] <= 0) {
          throw new Error(`O histórico contém ${campo} inválido.`);
        }
      }
      return {
        data: item.data,
        open: item.open,
        close: item.close,
        cambioAbertura: item.cambio_abertura,
        cambioFechamento: item.cambio_fechamento
      };
    });
  }

  dataFinalSemana(data) {
    const dia = new Date(`${data}T00:00:00Z`).getUTCDay();
    const ultimoDia = this.fonte === "cripto_binance" ? 0 : 5;
    const delta = (ultimoDia - dia + 7) % 7;
    return this.adicionarDias(data, delta);
  }

  dataFinalMes(data) {
    const [ano, mes] = data.split("-").map(Number);
    return new Date(Date.UTC(ano, mes, 0)).toISOString().slice(0, 10);
  }

  adicionarDias(data, dias) {
    const dataUtc = new Date(`${data}T00:00:00Z`);
    dataUtc.setUTCDate(dataUtc.getUTCDate() + dias);
    return dataUtc.toISOString().slice(0, 10);
  }

  agrupar(chaveDoGrupo) {
    const grupos = new Map();
    for (const item of this.dados) {
      const dataGrupo = chaveDoGrupo(item.data);
      grupos.set(dataGrupo, { data: dataGrupo, close: item.close });
    }
    return [...grupos.values()];
  }

  agruparSemanas() {
    return this.agrupar(data => this.dataFinalSemana(data));
  }

  agruparMeses() {
    return this.agrupar(data => this.dataFinalMes(data));
  }

  calcularIndicadores(timeframe, periodo) {
    const chave = `${timeframe}:${periodo}`;
    if (!this.indicadores.has(chave)) {
      const serie = this.series[timeframe].map(item => item.close);
      const rsi = Backtest.rsi(serie, periodo);
      const stoch = Backtest.stochRsi(
        rsi, periodo, this.suavizacao[0], this.suavizacao[1]
      );
      this.indicadores.set(chave, { RSI: rsi, SRSI_K: stoch.k, SRSI_D: stoch.d });
    }
    return this.indicadores.get(chave);
  }

  calcularIndicadoresDinamicos(timeframe, periodo, indiceDiario) {
    const chave = `${timeframe}:${periodo}:${indiceDiario}`;
    if (this.indicadoresDinamicos.has(chave)) {
      return this.indicadoresDinamicos.get(chave);
    }
    const data = this.dados[indiceDiario].data;
    const finalPeriodo = timeframe === "1wk"
      ? this.dataFinalSemana(data) : this.dataFinalMes(data);
    const serie = this.series[timeframe]
      .filter(item => item.data < finalPeriodo)
      .map(item => item.close);
    serie.push(this.dados[indiceDiario].close);
    const rsi = Backtest.rsi(serie, periodo);
    const stoch = Backtest.stochRsi(
      rsi, periodo, this.suavizacao[0], this.suavizacao[1]
    );
    const indicadores = { RSI: rsi, SRSI_K: stoch.k, SRSI_D: stoch.d };
    this.indicadoresDinamicos.set(chave, indicadores);
    return indicadores;
  }

  indiceSerie(timeframe, data) {
    const serie = this.series[timeframe];
    let inicio = 0;
    let fim = serie.length;
    while (inicio < fim) {
      const meio = (inicio + fim) >> 1;
      if (serie[meio].data <= data) inicio = meio + 1;
      else fim = meio;
    }
    return inicio - 1;
  }

  calcularDivergencias(timeframe, periodo, baixa) {
    const chave = `${timeframe}:${periodo}:${baixa}`;
    if (!this.divergencias.has(chave)) {
      const serie = this.series[timeframe];
      const rsi = this.calcularIndicadores(timeframe, periodo).RSI;
      const config = this.divergenciaConfig;
      const janela = config.janela_por_tempo?.[timeframe] || 0;
      const recencia = config.recencia_max_periodos_por_tempo?.[timeframe] || 0;
      const tipos = config.tipos_aceitos || [];
      const ordem = config.ordem_pivo || 2;
      const distancia = config.distancia_min_periodos || 0;
      const resultados = serie.map((_, indice) => {
        if (
          !janela || indice + 1 < janela ||
          rsi.slice(indice - janela + 1, indice + 1)
            .filter(valor => valor !== null).length < ordem * 2 + 2
        ) {
          return null;
        }
        const valor = Backtest.detectarDivergencia(serie, rsi, indice, {
          janela, recencia, ordem, distancia, tipos, baixa
        });
        return { atendida: Boolean(valor), valor };
      });
      this.divergencias.set(chave, resultados);
    }
    return this.divergencias.get(chave);
  }

  avaliarRegra(regra, indiceDiario) {
    if (regra.tipo === "grupo") {
      const condicoes = regra.condicoes.map(item => this.avaliarRegra(item, indiceDiario));
      const estados = condicoes.map(item => item.atendida);
      const atendida = regra.modo === "e"
        ? estados.includes(false) ? false : estados.includes(null) ? null : true
        : estados.includes(true) ? true : estados.includes(null) ? null : false;
      return { tipo: "grupo", modo: regra.modo, atendida, condicoes };
    }

    const timeframe = regra.tempo;
    const data = this.dados[indiceDiario].data;
    const indiceSerie = timeframe === "1d"
      ? indiceDiario : this.indiceSerie(timeframe, data);
    const parcial = timeframe !== "1d" && regra.candle === "atual" &&
      indiceSerie >= 0 && this.series[timeframe][indiceSerie].data < (
        timeframe === "1wk" ? this.dataFinalSemana(data) : this.dataFinalMes(data)
      );
    let indicadores;
    let indice;
    if (parcial) {
      indicadores = this.calcularIndicadoresDinamicos(
        timeframe, regra.periodo, indiceDiario
      );
      indice = indicadores[regra.tipo].length - 1;
    } else {
      indicadores = this.calcularIndicadores(timeframe, regra.periodo);
      indice = indiceSerie;
    }

    if (regra.tipo === "DIVERGENCIA_RSI") {
      const resultados = this.calcularDivergencias(
        timeframe, regra.periodo, regra.operador === "baixa"
      );
      const resultado = indice >= 0 ? resultados[indice] : null;
      return {
        ...regra,
        atendida: resultado ? resultado.atendida : null,
        valor_atual: resultado ? resultado.valor : null
      };
    }

    const valores = indicadores[regra.tipo];
    const valor = indice >= 0 ? valores[indice] : null;
    if (valor === null || !Number.isFinite(valor)) {
      return { ...regra, atendida: null, valor_atual: null };
    }
    let atendida = null;
    if (["gt", "gte", "lt", "lte", "between"].includes(regra.operador)) {
      atendida = {
        gt: () => valor > regra.valor,
        gte: () => valor >= regra.valor,
        lt: () => valor < regra.valor,
        lte: () => valor <= regra.valor,
        between: () => regra.min <= valor && valor <= regra.max
      }[regra.operador]();
    } else if (regra.operador === "acima_d") {
      const k = indicadores.SRSI_K;
      const d = indicadores.SRSI_D;
      // Empate não é cruzamento: vale o lado do último candle em que K e D diferiram.
      for (let i = indice; i >= 0 && k[i] !== null && d[i] !== null; i -= 1) {
        if (Math.abs(k[i] - d[i]) > 1e-9) {
          atendida = k[i] > d[i];
          break;
        }
      }
    } else if (["sobe", "cai"].includes(regra.operador)) {
      const anterior = indice > 0 ? valores[indice - 1] : null;
      if (anterior !== null && Number.isFinite(anterior)) {
        atendida = regra.operador === "sobe" ? valor > anterior : valor < anterior;
      }
    } else if (["cruza_acima", "cruza_abaixo"].includes(regra.operador)) {
      const k = indicadores.SRSI_K;
      const d = indicadores.SRSI_D;
      if (indice > 0 && k[indice - 1] !== null && d[indice - 1] !== null && d[indice] !== null) {
        atendida = regra.operador === "cruza_acima"
          ? k[indice - 1] <= d[indice - 1] && valor > d[indice]
          : k[indice - 1] >= d[indice - 1] && valor < d[indice];
      }
    }
    return { ...regra, atendida, valor_atual: valor };
  }

  seriesIndicadores() {
    const grupos = new Map();
    const visitar = regra => {
      if (regra.tipo === "grupo") {
        regra.condicoes.forEach(visitar);
        return;
      }
      // No diário o candle atual e o fechado são o mesmo no backtest.
      const candle = regra.tempo === "1d" ? "atual" : regra.candle;
      const chave = `${regra.tempo}:${regra.periodo}:${candle}`;
      if (!grupos.has(chave)) {
        grupos.set(chave, {
          tempo: regra.tempo, periodo: regra.periodo, candle,
          tipos: new Set(), limitesRsi: new Set(), limitesSrsi: new Set()
        });
      }
      const grupo = grupos.get(chave);
      const estocastico = regra.tipo.startsWith("SRSI_");
      grupo.tipos.add(estocastico ? "SRSI" : "RSI");
      const limites = estocastico ? grupo.limitesSrsi : grupo.limitesRsi;
      const valores = regra.operador === "between" ? [regra.min, regra.max]
        : ["gt", "gte", "lt", "lte"].includes(regra.operador) ? [regra.valor] : [];
      valores.forEach(valor => limites.add(valor));
    };
    this.perfil.etapas.forEach(etapa => visitar(etapa.regra));
    // O RSI é exibido em todos os tempos gráficos, mesmo sem regra de RSI na estratégia.
    const periodoPadrao = this.config?.geral?.rsi_periodo || 14;
    for (const [tempo, candle] of [["1mo", "fechado"], ["1wk", "fechado"], ["1d", "atual"]]) {
      const doTempo = [...grupos.values()].filter(grupo => grupo.tempo === tempo);
      if (doTempo.some(grupo => grupo.tipos.has("RSI"))) continue;
      if (doTempo.length) doTempo[0].tipos.add("RSI");
      else grupos.set(`${tempo}:${periodoPadrao}:${candle}`, {
        tempo, periodo: periodoPadrao, candle,
        tipos: new Set(["RSI"]), limitesRsi: new Set(), limitesSrsi: new Set()
      });
    }

    return [...grupos.values()].map(({ tempo, periodo, candle, tipos, limitesRsi, limitesSrsi }) => {
      const serie = tipo => this.dados.map((_, indice) => {
        const { valor_atual: valor } = this.avaliarRegra(
          { tipo, tempo, periodo, candle, operador: "gt", valor: 0 }, indice
        );
        return valor === null ? null : Math.round(valor * 100) / 100;
      });
      return {
        tempo, periodo, candle,
        rsi: tipos.has("RSI") ? serie("RSI") : null,
        k: tipos.has("SRSI") ? serie("SRSI_K") : null,
        d: tipos.has("SRSI") ? serie("SRSI_D") : null,
        limites_rsi: [...limitesRsi],
        limites_srsi: [...limitesSrsi]
      };
    });
  }

  // Mudanças de lado entre K e D nos tempos em que a estratégia usa "K acima do D".
  registrarCruzamentos() {
    const regras = new Map();
    const visitar = regra => {
      if (regra.tipo === "grupo") regra.condicoes.forEach(visitar);
      else if (regra.operador === "acima_d") {
        regras.set(`${regra.tempo}:${regra.periodo}:${regra.candle}`, regra);
      }
    };
    this.perfil.etapas.forEach(etapa => visitar(etapa.regra));
    const eventos = new Map();
    for (const regra of regras.values()) {
      let acima = null;
      for (let indice = 0; indice < this.dados.length; indice += 1) {
        const { atendida } = this.avaliarRegra(regra, indice);
        if (atendida === null) continue;
        if (acima !== null && atendida !== acima) {
          if (!eventos.has(indice)) eventos.set(indice, []);
          eventos.get(indice).push({ tempo: regra.tempo, direcao: atendida ? "cima" : "baixo" });
        }
        acima = atendida;
      }
    }
    return eventos;
  }

  confirmacaoValida(etapa, anteriores, indiceDiario) {
    const data = this.dados[indiceDiario].data;
    let semanaFechada = this.dataFinalSemana(data);
    if (semanaFechada > data) semanaFechada = this.adicionarDias(semanaFechada, -7);
    for (let atras = 1; atras < etapa.validade_semanas; atras += 1) {
      const fim = this.adicionarDias(semanaFechada, -7 * atras);
      // Primeiro pregão em que aquele candle semanal já estava fechado.
      const indice = this.indiceSerie("1d", this.adicionarDias(fim, -1)) + 1;
      const passado = this.avaliarRegra(etapa.regra, indice);
      // O mensal pode fechar no meio da semana em que o cruzamento vale.
      const ultimo = this.indiceSerie("1d", this.adicionarDias(fim, 6));
      if (passado.atendida === true && anteriores.every(item => [indice, ultimo]
        .some(momento => this.avaliarRegra(item.regra, momento).atendida === true))) {
        return { ...passado, confirmada_em: fim, validade_semanas: etapa.validade_semanas };
      }
    }
    return null;
  }

  avaliar(indiceDiario) {
    const etapas = this.perfil.etapas.map(etapa => ({
      ...etapa,
      resultado: this.avaliarRegra(etapa.regra, indiceDiario)
    }));
    const pendentes = etapas.filter(etapa => etapa.validade_semanas && etapa.resultado.atendida !== true);
    if (pendentes.length) {
      const encadear = typeof encadearEtapas === "function"
        ? encadearEtapas : require("./estrategias_ui.js").encadearEtapas;
      const cadeia = encadear(this.perfil.etapas).map(elo => elo.etapa);
      for (const etapa of pendentes) {
        const posicao = etapas.indexOf(etapa);
        const anteriores = cadeia.slice(0, cadeia.indexOf(this.perfil.etapas[posicao]));
        etapa.resultado = this.confirmacaoValida(etapa, anteriores, indiceDiario) || etapa.resultado;
      }
    }
    const valores = etapas.map(etapa => etapa.resultado.atendida);
    return {
      etapas,
      compra: valores.every(valor => valor === true),
      avaliavel: valores.every(valor => valor !== null)
    };
  }

  executar() {
    const sinais = [];
    const encadear = typeof encadearEtapas === "function"
      ? encadearEtapas : require("./estrategias_ui.js").encadearEtapas;
    const detalhesGatilhos = new Map();
    const liberacoes = new Map();
    let cadeia = [];
    let diasPorNivel = [];
    let nivelAnterior = 0;
    let diasAvaliaveis = 0;
    let sinalAnterior = false;
    let avaliacaoAtual = null;
    for (let indice = 0; indice < this.dados.length; indice += 1) {
      const resultado = this.avaliar(indice);
      if (resultado.avaliavel) diasAvaliaveis += 1;
      if (!cadeia.length) {
        cadeia = encadear(resultado.etapas);
        diasPorNivel = cadeia.map(() => 0);
      }
      let nivel = 0;
      while (nivel < cadeia.length && resultado.etapas[cadeia[nivel].indice].resultado.atendida === true) {
        diasPorNivel[nivel] += 1;
        nivel += 1;
      }
      // O último nível é o próprio sinal; os anteriores são liberações mapeáveis.
      const novas = [];
      for (let liberado = nivelAnterior; liberado < Math.min(nivel, cadeia.length - 1); liberado += 1) {
        novas.push(liberado);
      }
      if (novas.length) liberacoes.set(indice, novas);
      nivelAnterior = nivel;
      if (resultado.compra && !sinalAnterior) sinais.push(indice);
      if ((resultado.compra && !sinalAnterior) || novas.length) {
        detalhesGatilhos.set(indice, resultado.etapas.map((etapa, posicao) => ({
          nome: etapa.nome || `Etapa ${posicao + 1}`,
          atendida: etapa.resultado.atendida,
          resultado: etapa.resultado
        })));
      }
      sinalAnterior = resultado.compra;
      avaliacaoAtual = resultado;
    }

    const horizontes = {};
    for (const horizonte of [20, 60, 120]) {
      const retornos = sinais
        .filter(indice => indice + horizonte < this.dados.length)
        .map(indice =>
          (this.dados[indice + horizonte].close / this.dados[indice].close - 1) * 100
        );
      horizontes[String(horizonte)] = {
        amostra: retornos.length,
        retorno_medio: retornos.length
          ? retornos.reduce((soma, valor) => soma + valor, 0) / retornos.length : null,
        positivos: retornos.filter(valor => valor > 0).length
      };
    }

    const acumulacao = this.simularAcumulacao(sinais);
    const comprasPorData = new Map(acumulacao.detalhes_compras.map(compra => [compra.data, compra]));
    const indicesConfirmacoes = new Set(sinais);
    const cruzamentos = this.registrarCruzamentos();
    return {
      versao: 5,
      inicio: this.dados[0].data,
      fim: this.dados[this.dados.length - 1].data,
      periodos: this.dados.length,
      resultado: {
        id: this.perfil.id,
        revisao: this.perfil.revisao,
        nome: this.perfil.nome,
        dias_avaliaveis: diasAvaliaveis,
        sinais: sinais.length,
        compra_atual: avaliacaoAtual.compra,
        etapas_atuais: avaliacaoAtual.etapas,
        cadeia: cadeia.map(({ etapa, indice, tempos }, nivel) => ({
          nome: etapa.nome || `Etapa ${indice + 1}`, tempos, dias: diasPorNivel[nivel]
        })),
        horizontes,
        operacoes: {
          fechadas: 0,
          positivas: 0,
          retorno_medio: null,
          ultimas: [],
          posicao_aberta: null,
          ordem_pendente: null,
          saida_disponivel: false
        },
        acumulacao
      },
      graficos: {
        precos: this.dados.map((item, indice) => ({
          data: item.data,
          valor: item.close,
          gatilho: indicesConfirmacoes.has(indice),
          liberacoes: liberacoes.get(indice) || [],
          cruzamentos: cruzamentos.get(indice) || [],
          etapas_gatilho: detalhesGatilhos.get(indice) || [],
          compra: comprasPorData.has(item.data),
          preco_compra: comprasPorData.has(item.data) ? item.close : null,
          detalhes_compra: comprasPorData.get(item.data) || null
        })),
        patrimonio: acumulacao.serie_patrimonio,
        indicadores: this.seriesIndicadores()
      }
    };
  }

  simularAcumulacao(sinais) {
    const parametros = this.config?.simulacao_acumulacao || {};
    const modoCaixa = parametros.modo_caixa;
    const valorCompra = parametros.valor_compra_brl;
    const capitalInicial = parametros.capital_inicial_brl;
    const aporteMensal = parametros.aporte_mensal_brl;
    if (
      !["ilimitado", "limitado"].includes(modoCaixa) ||
      !Number.isFinite(valorCompra) || valorCompra <= 0 ||
      (modoCaixa === "limitado" && (
        !Number.isFinite(capitalInicial) || capitalInicial < 0 ||
        !Number.isFinite(aporteMensal) || aporteMensal < 0
      ))
    ) {
      throw new Error("Os parâmetros de acumulação são inválidos.");
    }
    const incremento = this.fonte === "cripto_binance" ? 1e-8 : 1;
    const diasCompra = new Set(sinais);
    let caixa = modoCaixa === "limitado" ? capitalInicial : 0;
    let totalAportado = caixa;
    let unidades = 0;
    let totalInvestido = 0;
    let mesAnterior = null;
    let mesesComAporte = 0;
    const compras = [];
    const seriePatrimonio = [];
    for (let indice = 0; indice < this.dados.length; indice += 1) {
      const item = this.dados[indice];
      const [ano, mes] = item.data.split("-").map(Number);
      const mesAtual = ano * 12 + mes;
      if (modoCaixa === "limitado" && mesAnterior !== null && aporteMensal) {
        const mesesPulados = mesAtual - mesAnterior;
        caixa += aporteMensal * mesesPulados;
        totalAportado += aporteMensal * mesesPulados;
        mesesComAporte += mesesPulados;
      }
      mesAnterior = mesAtual;
      if (diasCompra.has(indice) && (modoCaixa === "ilimitado" || caixa > 0)) {
        const disponivel = modoCaixa === "ilimitado" ? valorCompra : Math.min(caixa, valorCompra);
        const unidadesBrutas = disponivel / (item.cambioAbertura * item.close);
        const compradas = Math.floor(unidadesBrutas / incremento) * incremento;
        if (compradas > 0) {
          const valorBrl = compradas * item.cambioAbertura * item.close;
          unidades += compradas;
          totalInvestido += valorBrl;
          compras.push({
            data: item.data,
            valor_brl: valorBrl,
            preco_cotacao: item.close,
            cambio_brl: item.cambioAbertura,
            unidades: compradas
          });
          if (modoCaixa === "limitado") caixa = Math.max(0, caixa - valorBrl);
          else totalAportado += valorBrl;
        }
      }
      seriePatrimonio.push({
        data: item.data,
        aportado_brl: totalAportado,
        patrimonio_brl: unidades * item.close * item.cambioFechamento + caixa
      });
    }
    const ultima = this.dados[this.dados.length - 1];
    const valorPosicao = unidades * ultima.close * ultima.cambioFechamento;
    const patrimonio = valorPosicao + caixa;
    for (const compra of compras) {
      compra.valor_atual_brl = compra.unidades * ultima.close * ultima.cambioFechamento;
      compra.rentabilidade_brl = compra.valor_atual_brl - compra.valor_brl;
      compra.rentabilidade_percentual = (compra.valor_atual_brl / compra.valor_brl - 1) * 100;
    }
    return {
      modo_caixa: modoCaixa,
      valor_compra_brl: valorCompra,
      capital_inicial_brl: modoCaixa === "limitado" ? capitalInicial : 0,
      aporte_mensal_brl: modoCaixa === "limitado" ? aporteMensal : 0,
      moeda_cotacao: this.fonte === "cripto_binance" ? "USDT"
        : this.fonte === "acoes_sp500" ? "USD" : "BRL",
      meses_com_aporte: mesesComAporte,
      total_aportado_brl: totalAportado,
      total_investido_brl: totalInvestido,
      caixa_final_brl: caixa,
      unidades,
      valor_posicao_brl: valorPosicao,
      patrimonio_final_brl: patrimonio,
      valorizacao_brl: patrimonio - totalAportado,
      valorizacao_percentual: totalAportado ? (patrimonio / totalAportado - 1) * 100 : null,
      compras: compras.length,
      ultimas_compras: compras.slice(-5),
      detalhes_compras: compras,
      datas_compras: compras.map(item => item.data),
      serie_patrimonio: seriePatrimonio
    };
  }

  static rsi(serie, periodo) {
    const resultado = Array(serie.length).fill(null);
    let ganhoMedio = 0;
    let perdaMedia = 0;
    for (let indice = 0; indice < serie.length; indice += 1) {
      const delta = indice === 0 ? 0 : serie[indice] - serie[indice - 1];
      const ganho = delta > 0 ? delta : 0;
      const perda = delta < 0 ? -delta : 0;
      if (indice === 0) {
        ganhoMedio = ganho;
        perdaMedia = perda;
      } else {
        ganhoMedio = ganho / periodo + ganhoMedio * (1 - 1 / periodo);
        perdaMedia = perda / periodo + perdaMedia * (1 - 1 / periodo);
      }
      if (indice >= periodo - 1) {
        resultado[indice] = perdaMedia === 0
          ? 100 : 100 - 100 / (1 + ganhoMedio / perdaMedia);
      }
    }
    return resultado;
  }

  static stochRsi(rsi, periodo, suavizacaoK, suavizacaoD) {
    const bruto = Array(rsi.length).fill(null);
    for (let indice = periodo - 1; indice < rsi.length; indice += 1) {
      const janela = rsi.slice(indice - periodo + 1, indice + 1);
      const validos = janela.filter(valor => valor !== null);
      if (!validos.length) continue;
      const minimo = Math.min(...validos);
      const maximo = Math.max(...validos);
      if (maximo !== minimo) bruto[indice] = (rsi[indice] - minimo) / (maximo - minimo) * 100;
    }
    const k = Backtest.mediaMovel(bruto, suavizacaoK);
    const d = Backtest.mediaMovel(k, suavizacaoD);
    return { k, d };
  }

  static mediaMovel(serie, periodo) {
    const resultado = Array(serie.length).fill(null);
    for (let indice = 0; indice < serie.length; indice += 1) {
      const janela = serie.slice(indice - periodo + 1, indice + 1);
      const validos = janela.filter(valor => valor !== null);
      if (validos.length) {
        resultado[indice] = validos.reduce((soma, valor) => soma + valor, 0) / validos.length;
      }
    }
    return resultado;
  }

  static detectarDivergencia(serie, rsi, indice, opcoes) {
    const { janela, recencia, ordem, distancia, tipos, baixa } = opcoes;
    const inicio = indice - janela + 1;
    const pivots = [];
    for (let atual = inicio + ordem; atual < indice + 1 - ordem; atual += 1) {
      if (rsi[atual] === null) continue;
      const precoAtual = baixa ? -serie[atual].close : serie[atual].close;
      let fundo = true;
      for (let passo = 1; passo <= ordem; passo += 1) {
        const vizinhos = [atual - passo, atual + passo];
        if (vizinhos.some(vizinho =>
          rsi[vizinho] === null || serie[vizinho] === undefined
        )) {
          fundo = false;
          break;
        }
        if (vizinhos.some(vizinho => {
          const precoVizinho = baixa ? -serie[vizinho].close : serie[vizinho].close;
          return precoAtual > precoVizinho;
        })) {
          fundo = false;
          break;
        }
      }
      if (fundo) {
        pivots.push({
          indice: atual,
          preco: precoAtual,
          rsi: baixa ? 100 - rsi[atual] : rsi[atual]
        });
      }
    }
    if (pivots.length < 2) return null;
    const anterior = pivots[pivots.length - 2];
    const atual = pivots[pivots.length - 1];
    if (indice - atual.indice > recencia || atual.indice - anterior.indice < distancia) {
      return null;
    }
    if (
      tipos.includes("classica") &&
      atual.preco <= anterior.preco && atual.rsi > anterior.rsi
    ) {
      return "Clássica";
    }
    if (
      tipos.includes("oculta") &&
      atual.preco > anterior.preco && atual.rsi < anterior.rsi
    ) {
      return "Oculta";
    }
    return null;
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = Backtest;
}
if (typeof globalThis !== "undefined") {
  globalThis.Backtest = Backtest;
}
