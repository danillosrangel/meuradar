let agenteBacktestConfigEmCache = null;

function renderizarBacktest(config, fonte) {
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  if (!perfis.length) return "<p>Não há estratégias ativas para testar.</p>";
  const botoes = perfis.map(perfil => `<article class="backtest-perfil">
    <h3>${escaparEstrategia(perfil.nome)}</h3>
    <p>${escaparEstrategia(perfil.descricao)}</p>
    <div class="backtest-parametros">
      <label>Compra por gatilho (R$)
        <input type="number" min="0" step="any" required data-backtest-valor
          value="${escaparEstrategia(config.simulacao_acumulacao?.aporte_mensal_brl)}">
      </label>
      <label>Caixa
        <select data-backtest-modo>
          <option value="ilimitado">Ilimitado</option>
          <option value="limitado">Limitado</option>
        </select>
      </label>
    </div>
    <div class="backtest-parametros" data-backtest-caixa hidden>
      <label>Capital inicial (R$)
        <input type="number" min="0" step="any" required data-backtest-capital
          value="${escaparEstrategia(config.simulacao_acumulacao?.capital_inicial_brl)}">
      </label>
      <label>Aporte mensal ao caixa (R$)
        <input type="number" min="0" step="any" required data-backtest-aporte
          value="0">
      </label>
    </div>
    <p class="backtest-parametros-ajuda">Aportes não geram compras sozinhos. Altere os valores e execute novamente para simular outro cenário.</p>
    <button type="button" data-backtest-id="${escaparEstrategia(perfil.id)}"
      ${fonte ? "" : "disabled"}>Testar estratégia</button>
    <p data-backtest-status role="status" aria-live="polite"></p>
    <p class="backtest-aviso-parametros" data-backtest-aviso role="status" hidden></p>
    <div data-backtest-resultado></div>
  </article>`).join("");
  return `<p>O teste só é executado ao clicar; resultados ficam salvos neste navegador.</p>${botoes}`;
}

async function carregarConfigAgenteBacktest() {
  if (!agenteBacktestConfigEmCache) {
    agenteBacktestConfigEmCache = (async () => {
      const urls = [new URL("agente_config.json", location.href).href];
      if (typeof RADAR_CONFIG !== "undefined") {
        urls.push(`${RADAR_CONFIG.rawBase}/${RADAR_CONFIG.user}/${RADAR_CONFIG.repo}/${RADAR_CONFIG.branch}/agente_config.json`);
      }
      let ultimoErro = null;
      for (const url of [...new Set(urls)]) {
        try {
          const resposta = await fetch(url, { cache: "default" });
          if (!resposta.ok) {
            throw new Error(`Configuração do agente indisponível (HTTP ${resposta.status}).`);
          }
          const config = await resposta.json();
          if (!config || !Array.isArray(config.licoes)) {
            throw new Error("A configuração do agente está em formato inválido.");
          }
          return config;
        } catch (erro) {
          ultimoErro = erro;
        }
      }
      throw ultimoErro || new Error("Não foi possível carregar a configuração do agente.");
    })();
  }
  try {
    return await agenteBacktestConfigEmCache;
  } catch (erro) {
    agenteBacktestConfigEmCache = null;
    throw erro;
  }
}

function iniciarBacktestAtivo(container, fonte, ticker, config, ativo = {}, opcoes = {}) {
  let perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  const armazenamento = () => opcoes.armazenamento || localStorage;
  const chave = perfil => `backtest:v1:${JSON.stringify([fonte, ticker, perfil.id])}`;
  const assinatura = perfil => JSON.stringify([
    perfil.revisao, config.geral?.k_suavizacao, config.geral?.d_suavizacao,
    config.sinais_entrada?.divergencia_rsi
  ]);
  const parametrosExibidos = new WeakMap();
  const parametrosDoFormulario = cartao => {
    const modo = cartao.querySelector("[data-backtest-modo]").value;
    return {
      modo_caixa: modo,
      valor_compra_brl: cartao.querySelector("[data-backtest-valor]").valueAsNumber,
      capital_inicial_brl: modo === "limitado" ? cartao.querySelector("[data-backtest-capital]").valueAsNumber : 0,
      aporte_mensal_brl: modo === "limitado" ? cartao.querySelector("[data-backtest-aporte]").valueAsNumber : 0
    };
  };
  const avisarParametrosAlterados = cartao => {
    const aviso = cartao.querySelector("[data-backtest-aviso]");
    const exibidos = parametrosExibidos.get(cartao);
    const atuais = parametrosDoFormulario(cartao);
    const alterados = exibidos && Object.keys(atuais).some(campo => !Object.is(atuais[campo], exibidos[campo]));
    aviso.hidden = !alterados;
    aviso.textContent = alterados
      ? "Os valores foram alterados. O resultado exibido ainda usa os parâmetros anteriores; clique em Atualizar teste."
      : "";
  };
  const sincronizarCaixa = cartao => {
    cartao.querySelector("[data-backtest-caixa]").hidden =
      cartao.querySelector("[data-backtest-modo]").value !== "limitado";
  };
  for (const botao of container.querySelectorAll("button[data-backtest-id]")) {
    const perfil = perfis.find(item => item.id === botao.dataset.backtestId);
    if (!perfil) continue;
    const cartao = botao.closest(".backtest-perfil");
    const status = cartao.querySelector("[data-backtest-status]");
    try {
      const texto = armazenamento().getItem(chave(perfil));
      if (!texto) continue;
      const salvo = JSON.parse(texto);
      if (salvo.versao !== 1 || ![3, 4, 5].includes(salvo.backtest?.versao) ||
          salvo.perfil?.id !== perfil.id || !salvo.parametros ||
          !Number.isFinite(Date.parse(salvo.criado_em))) {
        throw new Error("O resultado salvo está em formato inválido ou desatualizado.");
      }
      const parametros = salvo.parametros;
      cartao.querySelector("[data-backtest-modo]").value = parametros.modo_caixa;
      cartao.querySelector("[data-backtest-valor]").value = parametros.valor_compra_brl;
      cartao.querySelector("[data-backtest-capital]").value = salvo.entradas?.capital ?? parametros.capital_inicial_brl;
      cartao.querySelector("[data-backtest-aporte]").value = salvo.entradas?.aporte ?? parametros.aporte_mensal_brl;
      sincronizarCaixa(cartao);
      parametrosExibidos.set(cartao, parametros);
      const resultado = cartao.querySelector("[data-backtest-resultado]");
      resultado.innerHTML = renderizarResultadoBacktest(salvo.backtest, salvo.perfil, config, ativo);
      const painelAgente = resultado.querySelector("[data-backtest-agente]");
      if (painelAgente) painelAgente.innerHTML = renderizarAnaliseAgente(
        salvo.backtest, ativo, salvo.config_agente, { message: salvo.erro_agente || "configuração indisponível" }
      );
      instalarDicasGrafico(resultado);
      avisarParametrosAlterados(cartao);
      botao.textContent = "Atualizar teste";
      const alterada = salvo.assinatura !== assinatura(perfil)
        ? " A estratégia ou os parâmetros do motor foram alterados desde este teste." : "";
      const detalhesAntigos = salvo.backtest.versao < 5
        ? " Atualize o teste para mapear as liberações da cadeia de pré-requisitos." : "";
      status.textContent = `Resultado salvo em ${new Date(salvo.criado_em).toLocaleString("pt-BR")}.${alterada}${detalhesAntigos}`;
    } catch (erro) {
      console.error("Não foi possível recuperar o backtest salvo.", erro);
      status.textContent = `Não foi possível recuperar o teste salvo: ${erro.message}`;
    }
  }
  const aoAlterarParametros = evento => {
    if (!evento.target.matches("[data-backtest-modo], [data-backtest-valor], [data-backtest-capital], [data-backtest-aporte]")) return;
    const cartao = evento.target.closest(".backtest-perfil");
    if (evento.target.matches("[data-backtest-modo]")) {
      sincronizarCaixa(cartao);
    }
    avisarParametrosAlterados(cartao);
  };
  container.addEventListener("input", aoAlterarParametros);
  container.addEventListener("change", aoAlterarParametros);
  container.addEventListener("click", async evento => {
    const botao = evento.target.closest("button[data-backtest-id]");
    if (!botao || botao.disabled) return;
    let perfil = perfis.find(item => item.id === botao.dataset.backtestId);
    if (!perfil) return;
    const cartao = botao.closest(".backtest-perfil");
    const status = cartao.querySelector("[data-backtest-status]");
    const resultado = cartao.querySelector("[data-backtest-resultado]");
    const campoValor = cartao.querySelector("[data-backtest-valor]");
    const modo = cartao.querySelector("[data-backtest-modo]").value;
    const campoCapital = cartao.querySelector("[data-backtest-capital]");
    const campoAporte = cartao.querySelector("[data-backtest-aporte]");
    const capital = campoCapital.valueAsNumber;
    const aporte = campoAporte.valueAsNumber;
    const valor = campoValor.valueAsNumber;
    if (!Number.isFinite(valor) || valor <= 0) {
      status.textContent = "Informe um valor de compra maior que zero.";
      campoValor.focus();
      return;
    }
    if (modo !== "ilimitado" && modo !== "limitado") {
      status.textContent = "Selecione um modo de caixa válido.";
      return;
    }
    if (modo === "limitado" && (!Number.isFinite(capital) || capital < 0)) {
      status.textContent = "Informe um capital inicial igual ou maior que zero.";
      campoCapital.focus();
      return;
    }
    if (modo === "limitado" && (!Number.isFinite(aporte) || aporte < 0)) {
      status.textContent = "Informe um aporte mensal igual ou maior que zero.";
      campoAporte.focus();
      return;
    }
    const entradas = { capital: campoCapital.value, aporte: campoAporte.value };
    botao.disabled = true;
    status.textContent = "Buscando os dados mais recentes e calculando a estratégia...";
    try {
      const dados = opcoes.atualizarDados ? await opcoes.atualizarDados() : null;
      if (dados) {
        ({ config, ativo } = dados);
        perfis = (config.estrategias || []).filter(item => item.ativa);
        perfil = perfis.find(item => item.id === botao.dataset.backtestId);
        if (!perfil) throw new Error("Esta estratégia não está mais ativa; recarregue a página.");
      }
      const configSimulacao = {
        ...config,
        simulacao_acumulacao: {
          ...config.simulacao_acumulacao,
          modo_caixa: modo,
          valor_compra_brl: valor,
          capital_inicial_brl: modo === "limitado" ? capital : 0,
          aporte_mensal_brl: modo === "limitado" ? aporte : 0
        }
      };
      const backtest = await Backtest.executarAtivo(fonte, ticker, perfil, configSimulacao,
        { atualizar: true, baseUrl: dados?.baseUrl });
      const resumoDados = ` Dados até ${String(backtest.fim).split("-").reverse().join("/")}, calculado às ${new Date().toLocaleTimeString("pt-BR")}.${dados?.aviso || ""}`;
      resultado.innerHTML = renderizarResultadoBacktest(backtest, perfil, configSimulacao, ativo);
      instalarDicasGrafico(resultado);
      parametrosExibidos.set(cartao, configSimulacao.simulacao_acumulacao);
      avisarParametrosAlterados(cartao);
      botao.textContent = "Atualizar teste";
      status.textContent = "Backtest concluído; atualizando a análise do agente...";
      if (typeof cartao.scrollIntoView === "function") {
        cartao.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      let configAgente = null;
      let erroAgente = null;
      try {
        const carregarAgente = opcoes.carregarAgente || carregarConfigAgenteBacktest;
        configAgente = await carregarAgente();
        const painelAgente = resultado.querySelector("[data-backtest-agente]");
        if (painelAgente) {
          painelAgente.innerHTML = renderizarAnaliseAgente(backtest, ativo, configAgente);
        }
        status.textContent = `Backtest e análise do agente concluídos.${resumoDados}`;
      } catch (erro) {
        erroAgente = erro;
        console.error("Não foi possível carregar a política do agente.", erro);
        const painelAgente = resultado.querySelector("[data-backtest-agente]");
        if (painelAgente) {
          painelAgente.innerHTML = renderizarAnaliseAgente(backtest, ativo, null, erroAgente);
        }
        status.textContent = `Backtest concluído; a configuração das lições do agente não foi carregada.${resumoDados}`;
      }
      try {
        armazenamento().setItem(chave(perfil), JSON.stringify({
          versao: 1, criado_em: new Date().toISOString(), perfil,
          assinatura: assinatura(perfil),
          parametros: configSimulacao.simulacao_acumulacao, backtest,
          entradas,
          config_agente: configAgente, erro_agente: erroAgente?.message || null
        }));
      } catch (erro) {
        console.error("Não foi possível salvar o backtest no navegador.", erro);
        status.textContent += ` Não foi possível salvar o resultado neste navegador: ${erro.message}`;
      }
    } catch (erro) {
      console.error("Erro ao executar o backtest sob demanda.", erro);
      status.textContent = `Não foi possível executar o backtest: ${erro.message}`;
    } finally {
      botao.disabled = false;
    }
  });
}

function renderizarResultadoBacktest(backtest, perfil, config, ativo) {
  const dados = backtest.resultado;
  const percentual = valor => Number.isFinite(valor)
    ? `${valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%` : "—";
  const moeda = valor => Number.isFinite(valor)
    ? `R$ ${valor.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—";
  const quantidade = valor => Number.isFinite(valor)
    ? valor.toLocaleString("pt-BR", { maximumFractionDigits: 8 }) : "—";
  const data = valor => typeof valor === "string" && /^\d{4}-\d{2}-\d{2}$/.test(valor)
    ? valor.split("-").reverse().join("/") : "—";
  const linhas = [20, 60, 120].map(periodos => {
    const item = dados.horizontes[String(periodos)];
    const positivos = item.amostra ? percentual(item.positivos / item.amostra * 100) : "—";
    return `<tr><td>${periodos}</td><td>${item.amostra}</td><td>${percentual(item.retorno_medio)}</td><td>${positivos}</td></tr>`;
  }).join("");
  const acumulacao = dados.acumulacao;
  const semCompras = acumulacao.compras === 0
    ? dados.sinais === 0
      ? `Nenhum sinal confirmou todos os pré-requisitos no período; o gatilho diário só vale com os tempos maiores atendidos. ${acumulacao.modo_caixa === "ilimitado"
        ? "Sem compras, não há aportes nem patrimônio acumulado no caixa ilimitado."
        : "O capital inicial e os aportes mensais permanecem em caixa."}`
      : "Houve sinais confirmados, mas nenhuma compra foi executada. Confira se o valor por compra e o caixa disponível permitem adquirir a quantidade mínima."
    : "";
  const moedaCotacao = escaparEstrategia(acumulacao.moeda_cotacao);
  const compras = acumulacao.detalhes_compras || acumulacao.ultimas_compras;
  const resumoCompras = compras.length
    ? `<details><summary>Rentabilidade de cada compra (${compras.length})</summary><ul>${compras.map(item =>
      `<li>${data(item.data)}: ${moeda(item.valor_brl)} · ${quantidade(item.unidades)} unidades a ${quantidade(item.preco_cotacao)} ${moedaCotacao} · retorno ${moeda(item.rentabilidade_brl)} (${percentual(item.rentabilidade_percentual)})</li>`
    ).join("")}</ul></details>`
    : "<p>Nenhuma compra executada no período.</p>";
  const insuficiente = !dados.dias_avaliaveis
    ? "<p>Histórico insuficiente para avaliar todas as etapas.</p>" : "";
  const estrategiaHtml = dados.etapas_atuais && typeof renderizarResultadoRegra === "function"
    ? renderizarEtapasBacktest(dados.etapas_atuais)
    : "<p>O motor não retornou os detalhes das regras avaliadas.</p>";
  const graficos = renderizarGraficosBacktest(backtest);
  return `<p>Histórico: ${data(backtest.inicio)} a ${data(backtest.fim)} (${backtest.periodos} candles diários).</p>
    <p>Sinais distintos: ${dados.sinais} · dias com etapas avaliáveis: ${dados.dias_avaliaveis}.</p>
    ${insuficiente}
    ${semCompras ? `<p class="backtest-sem-compras">${semCompras}</p>` : ""}
    <h4>Estratégia testada: ${escaparEstrategia(perfil.nome)}</h4>
    <h5>Condições da estratégia no último candle</h5>
    ${estrategiaHtml}
    ${graficos}
    <div class="backtest-tabela"><table>
      <thead><tr><th>Períodos</th><th>Amostra</th><th>Retorno médio</th><th>Positivos</th></tr></thead>
      <tbody>${linhas}</tbody>
    </table></div>
    <h4>Simulação de acumulação de patrimônio</h4>
    <p>Caixa: ${acumulacao.modo_caixa === "ilimitado" ? "ilimitado" : `limitado · capital inicial ${moeda(acumulacao.capital_inicial_brl)} · aporte mensal ${moeda(acumulacao.aporte_mensal_brl)}`} · compra por gatilho: ${moeda(acumulacao.valor_compra_brl)} · total aportado: ${moeda(acumulacao.total_aportado_brl)}.</p>
    <p>Compras: ${acumulacao.compras} · investido: ${moeda(acumulacao.total_investido_brl)} · caixa final: ${moeda(acumulacao.caixa_final_brl)}.</p>
    <p>Posição final: ${moeda(acumulacao.valor_posicao_brl)} · patrimônio final: ${moeda(acumulacao.patrimonio_final_brl)}.</p>
    <p>Valorização acumulada: ${moeda(acumulacao.valorizacao_brl)} (${percentual(acumulacao.valorizacao_percentual)} sobre o total aportado).</p>
    ${resumoCompras}
    <section class="analise-agente" data-backtest-agente aria-live="polite">
      ${renderizarAnaliseAgente(backtest, ativo, null, null, true)}
    </section>
    <p>O backtest usa candles diários fechados e supõe uma compra no mesmo preço de fechamento quando surge um novo sinal. Essa é uma aproximação otimista: não há garantia de executar nesse preço depois da confirmação. Sinais intradiários não podem ser reconstruídos sem histórico intradiário. No caixa limitado, aportes são creditados no primeiro candle do mês e não geram compras sozinhos. As posições são mantidas sem vendas técnicas. Compras internacionais usam a última cotação BCB anterior ao dia; a avaliação final usa a última taxa diária disponível. USD é convertido para reais e USDT é aproximado pela paridade com USD.</p>
    <p>Cada ativo é simulado separadamente com o mesmo capital; não some os resultados entre ativos. Compras consideram unidades inteiras, exceto cripto com precisão aproximada de 8 casas; lotes mínimos e regras da corretora não são reproduzidos. Custos, impostos e proventos não são simulados separadamente. Os limiares são heurísticos, não otimizados por ativo; filtros da classe não são reconstruídos e sinais podem se sobrepor. O candle diário fechado aproxima, mas não reproduz, alertas intradiários. Amostras pequenas são pouco confiáveis; resultados passados não garantem resultados futuros.</p>`;
}

function detalhesRegraBacktest(regra) {
  const estado = regra.atendida === true ? "Atendida" : regra.atendida === false ? "Não atendida" : "Indisponível";
  if (regra.tipo === "grupo") {
    const nome = regra.modo === "e" ? "Todas as condições" : "Qualquer condição";
    return `${estado}: ${nome}${textoValidade(regra)}\n${regra.condicoes.map(detalhesRegraBacktest).join("\n")}`;
  }
  return `${estado}: ${textoRegra(regra)}`;
}

function renderizarEtapasBacktest(etapas) {
  return `<div class="etapas-backtest">${encadearEtapas(etapas).map(({ etapa, bloqueadaPor }, indice) => {
    const estado = bloqueadaPor ? "🔒" : etapa.resultado.atendida === true ? "✅" : etapa.resultado.atendida === false ? "❌" : "⚪";
    const aguarda = bloqueadaPor ? ` — aguarda ${escaparEstrategia(bloqueadaPor)}` : "";
    const detalhes = [etapa.descricao, etapa.exemplo ? `Exemplo: ${etapa.exemplo}` : "", detalhesRegraBacktest(etapa.resultado)]
      .filter(Boolean).join("\n");
    return `<details class="etapa-backtest">
      <summary title="${escaparEstrategia(detalhes)}">${estado} ${escaparEstrategia(etapa.nome)}${indice === etapas.length - 1 ? " (gatilho)" : ""}${aguarda}</summary>
      <p>${escaparEstrategia(etapa.descricao)} ${etapa.exemplo ? `Exemplo: ${escaparEstrategia(etapa.exemplo)}` : ""}</p>
      <ul>${renderizarResultadoRegra(etapa.resultado)}</ul>
    </details>`;
  }).join("")}</div><p class="etapas-ajuda">Passe o mouse ou selecione uma condição para ver detalhes.</p>`;
}

function renderizarGraficosBacktest(backtest) {
  const graficos = backtest.graficos;
  if (!graficos || !Array.isArray(graficos.precos) || !Array.isArray(graficos.patrimonio)) {
    return "<p>O histórico não contém séries suficientes para desenhar os gráficos do backtest.</p>";
  }
  const total = Math.min(graficos.precos.length, graficos.patrimonio.length);
  if (!total) return "<p>O histórico não contém séries suficientes para desenhar os gráficos do backtest.</p>";
  const passo = Math.ceil(total / 220);
  const indices = new Set([0, total - 1]);
  for (let indice = 0; indice < total; indice += passo) indices.add(indice);
  graficos.precos.slice(0, total).forEach((item, indice) => {
    if (item.gatilho || item.liberacoes?.length || item.compra || item.cruzamentos?.length) indices.add(indice);
  });
  const indicesExibidos = [...indices].sort((a, b) => a - b);
  const precos = indicesExibidos.map(indice => graficos.precos[indice]);
  const patrimonio = indicesExibidos.map(indice => graficos.patrimonio[indice]);
  const moeda = valor => Number.isFinite(valor)
    ? `R$ ${valor.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—";
  const numero = valor => Number.isFinite(valor)
    ? valor.toLocaleString("pt-BR", { maximumFractionDigits: 8 }) : "—";
  const dicas = precos.map(item => {
    const data = /^\d{4}-\d{2}-\d{2}$/.test(item.data)
      ? item.data.split("-").reverse().join("/") : item.data;
    const etapasGatilho = item.etapas_gatilho || [];
    const etapas = encadearEtapas(etapasGatilho);
    const rotulosTempo = { "1mo": "Mensal", "1wk": "Semanal", "1d": "Diário" };
    const estado = (atendida, bloqueadaPor) => bloqueadaPor ? `Aguarda ${bloqueadaPor}`
      : atendida === true ? "Atendida" : atendida === false ? "Não atendida" : "Indisponível";
    const resumoEtapas = etapas.map(({ etapa, tempos, bloqueadaPor }) => {
      const atendida = bloqueadaPor ? null : etapa.atendida;
      const classe = atendida === true ? "atendida" : atendida === false ? "nao-atendida" : "indisponivel";
      const icone = bloqueadaPor ? "🔒" : atendida === true ? "✓" : atendida === false ? "×" : "?";
      const tempo = tempos.map(item => rotulosTempo[item] || item).join(" · ");
      return `<li><span class="grafico-estado ${classe}" aria-hidden="true">${icone}</span>` +
        `<span>${escaparEstrategia(etapa.nome)}${tempo ? `<small>${escaparEstrategia(tempo)}</small>` : ""}</span>` +
        `<span class="grafico-estado-texto">${bloqueadaPor ? "Aguarda" : estado(atendida)}</span></li>`;
    }).join("");
    const detalhesAntigos = backtest.versao === 3 || etapasGatilho.some(etapa => !etapa.resultado)
      ? "<p>Atualize o teste para ver os valores históricos dos pré-requisitos.</p>" : "";
    const detalhesEtapas = etapas.map(({ etapa, tempos, bloqueadaPor }) => `<section class="grafico-detalhe-etapa">
      <h4>${escaparEstrategia(etapa.nome)} <span>${escaparEstrategia(tempos.map(item => rotulosTempo[item] || item).join(" · "))} · ${escaparEstrategia(estado(etapa.atendida, bloqueadaPor))}</span></h4>
      ${etapa.resultado ? `<ul>${renderizarResultadoRegra(etapa.resultado)}</ul>` : ""}
    </section>`).join("");
    const compra = item.detalhes_compra;
    const compraResumo = compra ? `Investido: ${moeda(compra.valor_brl)} · Retorno: ${numero(compra.rentabilidade_percentual)}%` : "";
    const compraDetalhes = compra
      ? `<p>Preço: ${escaparEstrategia(numero(compra.preco_cotacao))} ${escaparEstrategia(backtest.resultado.acumulacao.moeda_cotacao)}<br>
        Investido: ${escaparEstrategia(moeda(compra.valor_brl))} · ${escaparEstrategia(numero(compra.unidades))} unidades<br>
        Retorno até ${escaparEstrategia(backtest.fim.split("-").reverse().join("/"))}: ${escaparEstrategia(moeda(compra.rentabilidade_brl))} (${escaparEstrategia(numero(compra.rentabilidade_percentual))}%)</p>`
      : "";
    const criarDica = (titulo, compraSelecionada = false) => {
      const cabecalho = `${titulo} · ${data}`;
      const resumo = `<strong class="grafico-dica-titulo">${escaparEstrategia(titulo)} <span>${escaparEstrategia(data)}</span></strong>` +
        (compraSelecionada && compraResumo ? `<p>${escaparEstrategia(compraResumo)}</p>` : "") +
        (resumoEtapas ? `<ul class="grafico-resumo-etapas">${resumoEtapas}</ul>` : "") +
        `<small class="grafico-dica-acao">Clique para ver detalhes →</small>`;
      const detalhes = `<h3>${escaparEstrategia(cabecalho)}</h3>` +
        (compraSelecionada ? compraDetalhes : "") +
        `<p>Condições nesta data</p>${detalhesEtapas}${detalhesAntigos}`;
      const estados = etapas.map(({ etapa, bloqueadaPor }) => `${etapa.nome}: ${estado(etapa.atendida, bloqueadaPor)}`).join(". ");
      return { resumo, detalhes, rotulo: `${cabecalho}. ${estados}${estados ? ". " : ""}Abra para ver detalhes.` };
    };
    return {
      gatilho: criarDica("Sinal confirmado"),
      compra: criarDica("Compra", true),
      liberacoes: (item.liberacoes || []).map(nivel =>
        [nivel, criarDica(`Liberação: ${backtest.resultado.cadeia[nivel].nome}`)])
    };
  });
  const cadeia = backtest.resultado?.cadeia || [];
  const coresTempo = { "1mo": "#db61a2", "1wk": "#39c5cf", "1d": "#e3b341" };
  const niveis = cadeia.slice(0, -1).map((elo, nivel) => ({
    nome: elo.nome,
    cor: coresTempo[elo.tempos?.[0]] || Object.values(coresTempo)[nivel % 3],
    indices: precos.map((item, indice) => item.liberacoes?.includes(nivel) ? indice : null).filter(indice => indice !== null)
  }));
  const travada = cadeia.find(elo => !elo.dias);
  const funil = cadeia.length
    ? `<p class="cadeia-funil"><strong>Cadeia (dias liberados):</strong> ${cadeia.map(elo =>
      `${escaparEstrategia(elo.nome)} <b>${elo.dias}</b>`).join(" → ")}.${travada
      ? ` Trava em ${escaparEstrategia(travada.nome)}, por isso não há sinal.` : ""}</p>`
    : "";
  const linhas = renderizarGraficoSvg(
    "Preço, gatilhos e compras simuladas",
    ["Fechamento"],
    [precos.map(item => item.valor)],
    [precos.map(item => item.gatilho), precos.map(item => item.compra ? item.preco_compra : null)],
    precos.map(item => item.data),
    ["#2f81f7"],
    valor => valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 }),
    indicesExibidos,
    dicas,
    niveis,
    renderizarRegistroCruzamentos(precos) + renderizarRegistroGatilhos(cadeia, niveis, precos) +
      renderizarIndicadoresBacktest(graficos.indicadores, graficos.precos.slice(0, total), indicesExibidos, niveis),
    precos.map(item => item.cruzamentos || [])
  );
  const evolucaoPatrimonial = renderizarGraficoSvg(
    "Patrimônio acumulado e total aportado",
    ["Patrimônio", "Total aportado"],
    [
      patrimonio.map(item => item.patrimonio_brl),
      patrimonio.map(item => item.aportado_brl)
    ],
    [],
    patrimonio.map(item => item.data),
    ["#3fb950", "#8b949e"],
    valor => `R$ ${valor.toLocaleString("pt-BR", { maximumFractionDigits: 0 })}`,
    indicesExibidos
  );
  const linhasCoincidem = graficos.patrimonio.slice(0, total).every(item =>
    Number.isFinite(item.patrimonio_brl) && item.patrimonio_brl === item.aportado_brl
  );
  return `<section class="graficos-backtest" aria-label="Gráficos do backtest">
    <h4>Visualização do backtest</h4>
    <p>Passe o mouse sobre um ponto para ver o resumo e clique para abrir os detalhes. O gatilho diário depende do semanal, que depende do mensal: só há sinal com a cadeia completa. Compras usam o fechamento do novo sinal, quando há caixa suficiente.</p>
    ${funil}${linhas}${linhasCoincidem ? "<p>As linhas do patrimônio e do total aportado coincidem neste período.</p>" : ""}${evolucaoPatrimonial}
  </section>`;
}

const AREA_GRAFICO = { largura: 760, esquerda: 78, direita: 18 };

const formatarDataGrafico = data => data.split("-").reverse().join("/");

function renderizarRegistroGatilhos(cadeia, niveis, precos) {
  if (!cadeia.length) return "";
  const linhas = [...niveis, {
    nome: `${cadeia[cadeia.length - 1].nome} (sinal de compra)`,
    cor: "#f0ad4e",
    indices: precos.map((item, indice) => item.gatilho ? indice : null).filter(indice => indice !== null)
  }];
  return `<div class="grafico-registro"><strong>Registro dos gatilhos</strong><ul>${linhas.map(({ nome, cor, indices }) =>
    `<li style="--cor-serie:${cor}"><span>${escaparEstrategia(nome)} · ${indices.length}</span>${indices.length
      ? indices.map(indice => `<time datetime="${escaparEstrategia(precos[indice].data)}">${escaparEstrategia(formatarDataGrafico(precos[indice].data))}</time>`).join("")
      : "<em>nenhum no período</em>"}</li>`
  ).join("")}</ul></div>`;
}

function renderizarEixoDatas(datas, x, topo, base) {
  const meses = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
  const mes = data => Number(data.slice(0, 4)) * 12 + Number(data.slice(5, 7)) - 1;
  const intervalo = mes(datas[datas.length - 1]) - mes(datas[0]);
  const passo = [1, 2, 3, 6, 12].find(item => intervalo / item <= 10) || 24;
  let marcas = datas.map((data, indice) => indice && mes(data) !== mes(datas[indice - 1]) && mes(data) % passo === 0
    ? { indice, rotulo: `${meses[mes(data) % 12]}/${data.slice(2, 4)}`, ancora: "middle" } : null
  ).filter(Boolean);
  // Períodos curtos não têm viradas de mês suficientes.
  if (marcas.length < 2) {
    marcas = [[0, "start"], [datas.length - 1, "end"]]
      .map(([indice, ancora]) => ({ indice, ancora, rotulo: formatarDataGrafico(datas[indice]) }));
  }
  return marcas.map(({ indice, rotulo, ancora }) =>
    `<line x1="${x(indice)}" y1="${topo}" x2="${x(indice)}" y2="${base}" class="grafico-grade-data"/>` +
    `<text x="${x(indice)}" y="${base + 18}" text-anchor="${ancora}" class="grafico-eixo">${escaparEstrategia(rotulo)}</text>`
  ).join("");
}

function renderizarLeituras(indices, x, altura, descrever) {
  return indices.map((indice, posicao) => {
    const inicio = posicao ? (x(indices[posicao - 1]) + x(indice)) / 2 : x(indice);
    const fim = posicao < indices.length - 1 ? (x(indice) + x(indices[posicao + 1])) / 2 : x(indice);
    return `<rect x="${inicio}" y="0" width="${fim - inicio}" height="${altura}" fill="transparent"><title>${escaparEstrategia(descrever(indice))}</title></rect>`;
  }).join("");
}

function renderizarIndicadoresBacktest(indicadores, precos, exibidos, niveis = []) {
  if (!indicadores?.length) {
    return "<p>Execute o teste novamente para ver os indicadores da estratégia.</p>";
  }
  const { largura, esquerda, direita } = AREA_GRAFICO;
  const altura = 110;
  const ultimo = precos.length - 1;
  const x = indice => esquerda + (ultimo ? indice / ultimo * (largura - esquerda - direita) : 0);
  const y = valor => 8 + (100 - valor) / 100 * (altura - 16);
  const sinais = precos.map((item, indice) => ({ ...item, indice })).filter(item => item.gatilho || item.compra);
  const marcas = sinais.map(({ indice, compra }) =>
    `<line x1="${x(indice)}" y1="${y(100)}" x2="${x(indice)}" y2="${y(0)}" class="grafico-marca-${compra ? "compra" : "gatilho"}"/>`
  ).join("");
  const liberacoes = niveis.map(({ cor }, nivel) => `<g data-nivel="${nivel}">${precos.map((item, indice) =>
    item.liberacoes?.includes(nivel)
      ? `<line x1="${x(indice)}" y1="${y(100)}" x2="${x(indice)}" y2="${y(0)}" stroke="${cor}" class="grafico-marca-liberacao"/>` : ""
  ).join("")}</g>`).join("");
  const numero = valor => Number.isFinite(valor) ? valor.toLocaleString("pt-BR", { maximumFractionDigits: 1 }) : "—";
  const painel = (nome, linhas, limites) => {
    if (!linhas.some(({ valores }) => valores.some(Number.isFinite))) {
      return `<p class="grafico-indicador-nome">${nome}: histórico insuficiente.</p>`;
    }
    const grade = (limites.length ? limites : [50]).map(limite =>
      `<line x1="${esquerda}" y1="${y(limite)}" x2="${largura - direita}" y2="${y(limite)}" class="grafico-limite"/>` +
      `<text x="${esquerda - 8}" y="${y(limite) + 4}" text-anchor="end" class="grafico-eixo">${numero(limite)}</text>`
    ).join("");
    const polilinhas = linhas.map(({ valores, cor }) => `<polyline points="${valores.map((valor, indice) =>
      Number.isFinite(valor) ? `${x(indice)},${y(valor)}` : "").filter(Boolean).join(" ")}" fill="none" stroke="${cor}" stroke-width="1.5"/>`
    ).join("");
    const pontos = linhas.flatMap(({ valores }) => sinais
      .filter(({ gatilho, indice }) => gatilho && Number.isFinite(valores[indice]))
      .map(({ indice }) => `<circle cx="${x(indice)}" cy="${y(valores[indice])}" r="3.5" class="grafico-ponto-gatilho"/>`)
    ).join("");
    const leituras = renderizarLeituras(exibidos, x, altura, indice => {
      const valores = linhas.map(linha => `${linha.nome}: ${numero(linha.valores[indice])}`).join(" · ");
      const sinal = precos[indice].compra ? " · Compra" : precos[indice].gatilho ? " · Sinal confirmado" : "";
      const liberado = (precos[indice].liberacoes || []).filter(nivel => niveis[nivel])
        .map(nivel => ` · Liberação: ${niveis[nivel].nome}`).join("");
      return `${formatarDataGrafico(precos[indice].data)} · ${valores}${liberado}${sinal}`;
    });
    const eixo = renderizarEixoDatas(precos.map(item => item.data), x, y(100), y(0));
    const legenda = linhas.map(({ nome: linha, cor }) => `<i style="color:${cor}">${linha}</i>`).join(" ");
    return `<p class="grafico-indicador-nome">${nome} ${legenda}</p>
      <svg viewBox="0 0 ${largura} ${altura + 18}" role="img" aria-label="${nome}">${eixo}${grade}${liberacoes}${marcas}${polilinhas}${pontos}${leituras}</svg>`;
  };
  const tempos = [["1mo", "Mensal"], ["1wk", "Semanal"], ["1d", "Diário"]]
    .filter(([tempo]) => indicadores.some(item => item.tempo === tempo));
  const inicial = (tempos.find(([tempo]) => tempo === "1wk") || tempos[0])[0];
  const botoes = tempos.map(([tempo, nome]) =>
    `<button type="button" data-indicador-tempo="${tempo}" aria-pressed="${tempo === inicial}">${nome}</button>`
  ).join("");
  const paineis = tempos.map(([tempo]) =>
    `<div data-indicadores="${tempo}"${tempo === inicial ? "" : " hidden"}>${indicadores
      .filter(item => item.tempo === tempo).map(item => {
        const formacao = tempo !== "1d" && item.candle === "atual" ? " (em formação)" : "";
        return (item.rsi ? painel(`RSI ${item.periodo}${formacao}`,
          [{ nome: "RSI", valores: item.rsi, cor: "#a371f7" }], item.limites_rsi) : "") +
          (item.k ? painel(`StochRSI ${item.periodo}${formacao}`, [
            { nome: "K", valores: item.k, cor: "#2f81f7" },
            { nome: "D", valores: item.d, cor: "#f0883e" }
          ], item.limites_srsi) : "");
      }).join("")}</div>`
  ).join("");
  return `<div class="grafico-indicadores"><div class="grafico-indicadores-tempos" role="group" aria-label="Tempo dos indicadores">Indicadores ${botoes}</div>${paineis}</div>`;
}

function textoCruzamento({ tempo, direcao }) {
  const nome = { "1mo": "mensal", "1wk": "semanal", "1d": "diário" }[tempo] || tempo;
  return `StochRSI ${nome}: K cruzou D para ${direcao === "cima" ? "cima" : "baixo"}`;
}

function renderizarRegistroCruzamentos(precos) {
  const eventos = precos.flatMap(item => (item.cruzamentos || []).map(evento => ({ ...evento, data: item.data })));
  if (!eventos.length) return "";
  return `<details><summary>Cruzamentos registrados (${eventos.length})</summary><ul>${eventos.map(evento =>
    `<li>${evento.direcao === "cima" ? "▲" : "▼"} ${formatarDataGrafico(evento.data)} · ${escaparEstrategia(textoCruzamento(evento))}</li>`
  ).join("")}</ul></details>`;
}

function renderizarGraficoSvg(titulo, nomesSeries, series, marcadores, datas, cores, formatarValor, posicoes, dicas = [], niveis = [], complemento = "", cruzamentos = []) {
  const { largura, esquerda, direita } = AREA_GRAFICO;
  const altura = 260;
  const margem = { esquerda, direita, topo: 22, baixo: 36 };
  const valores = [...series.flat(), ...(marcadores[1] || [])].filter(Number.isFinite);
  if (!valores.length || !datas.length) return "";
  let minimo = Math.min(...valores);
  let maximo = Math.max(...valores);
  const valoresConstantes = minimo === maximo;
  if (minimo === maximo) {
    const espaco = Math.abs(minimo) * 0.05 || 1;
    minimo -= espaco;
    maximo += espaco;
  }
  const amplitude = maximo - minimo;
  const primeiraPosicao = posicoes[0];
  const amplitudePosicoes = posicoes[posicoes.length - 1] - primeiraPosicao;
  const x = indice => margem.esquerda + (amplitudePosicoes
    ? (posicoes[indice] - primeiraPosicao) / amplitudePosicoes * (largura - margem.esquerda - margem.direita) : 0);
  const y = valor => margem.topo +
    (maximo - valor) / amplitude * (altura - margem.topo - margem.baixo);
  const grade = (valoresConstantes ? [1.5] : [0, 1, 2, 3]).map(indice => {
    const proporcao = indice / 3;
    const valor = maximo - amplitude * proporcao;
    const posicaoY = margem.topo + proporcao * (altura - margem.topo - margem.baixo);
    return `<line x1="${margem.esquerda}" y1="${posicaoY}" x2="${largura - margem.direita}" y2="${posicaoY}" class="grafico-grade"/>` +
      `<text x="${margem.esquerda - 8}" y="${posicaoY + 4}" text-anchor="end" class="grafico-eixo">${escaparEstrategia(formatarValor(valor))}</text>`;
  }).join("");
  const polilinhas = series.map((valoresSerie, indiceSerie) => {
    const pontos = valoresSerie.map((valor, indice) =>
      Number.isFinite(valor) ? `${x(indice)},${y(valor)}` : ""
    ).filter(Boolean).join(" ");
    return pontos ? `<polyline points="${pontos}" fill="none" stroke="${cores[indiceSerie]}" stroke-width="2.5"${indiceSerie ? ' stroke-dasharray="6 4"' : ""} stroke-linejoin="round" stroke-linecap="round"/>` : "";
  }).join("");
  const atributosDica = dica => `tabindex="0" role="button" aria-haspopup="dialog" data-dica="${escaparEstrategia(dica.resumo)}" data-detalhes="${escaparEstrategia(dica.detalhes)}" aria-label="${escaparEstrategia(dica.rotulo)}"`;
  const pontosGatilho = (marcadores[0] || []).map((gatilho, indice) => gatilho
    ? `<circle cx="${x(indice)}" cy="${y(series[0][indice])}" r="5" class="grafico-gatilho" ${atributosDica(dicas[indice].gatilho)}></circle>`
    : "").join("");
  const pontosLiberacao = niveis.map(({ indices, cor }, nivel) =>
    `<g data-nivel="${nivel}">${indices.map(indice => {
      const dica = dicas[indice].liberacoes.find(([item]) => item === nivel)[1];
      return `<line x1="${x(indice)}" y1="${margem.topo}" x2="${x(indice)}" y2="${altura - margem.baixo}" stroke="${cor}" class="grafico-marca-liberacao"/>` +
        `<circle cx="${x(indice)}" cy="${y(series[0][indice])}" r="${Math.max(4, 8 - nivel * 3)}" class="grafico-liberacao" stroke="${cor}" ${atributosDica(dica)}></circle>`;
    }).join("")}</g>`
  ).join("");
  const filtros = niveis.length
    ? `<div class="grafico-niveis">Gatilhos no gráfico: ${niveis.map(({ nome, indices, cor }, nivel) =>
      `<label style="color:${cor}"><input type="checkbox" checked data-nivel-filtro="${nivel}"> ${escaparEstrategia(nome)} (${indices.length})</label>`
    ).join("")}</div>`
    : "";
  const pontosCompra = (marcadores[1] || []).map((preco, indice) => Number.isFinite(preco)
    ? `<path d="M ${x(indice)} ${y(preco)} l -7 -12 h 14 Z" class="grafico-compra" ${atributosDica(dicas[indice].compra)}></path>`
    : "").join("");
  const legenda = nomesSeries.map((nome, indice) =>
    `<span><i style="--cor-serie:${cores[indice]}"></i>${escaparEstrategia(nome)}</span>`
  ).join("") + (marcadores.length
    ? '<span><i class="legenda-gatilho"></i>Sinal de compra</span><span><i class="legenda-compra"></i>Compra simulada</span>' : "") +
    (cruzamentos.some(eventos => eventos.length) ? "<span>▲▼ Cruzamento do StochRSI</span>" : "");
  const marcasCruzamento = cruzamentos.flatMap((eventos, indice) => eventos.map(evento => {
    const cor = evento.direcao === "cima" ? "#3fb950" : "#f85149";
    return `<g class="grafico-cruzamento"><title>${escaparEstrategia(`${formatarDataGrafico(datas[indice])} · ${textoCruzamento(evento)}`)}</title>` +
      `<line x1="${x(indice)}" y1="${margem.topo}" x2="${x(indice)}" y2="${altura - margem.baixo}" stroke="${cor}" stroke-width="1" opacity="0.5"/>` +
      `<text x="${x(indice)}" y="${margem.topo - 6}" text-anchor="middle" fill="${cor}" font-size="12">${evento.direcao === "cima" ? "▲" : "▼"}</text></g>`;
  })).join("");
  const indices = datas.map((_, indice) => indice);
  const eixo = renderizarEixoDatas(datas, x, margem.topo, altura - margem.baixo);
  const leituras = renderizarLeituras(indices, x, altura - margem.baixo, indice =>
    `${formatarDataGrafico(datas[indice])} · ${nomesSeries.map((nome, serie) =>
      `${nome}: ${Number.isFinite(series[serie][indice]) ? formatarValor(series[serie][indice]) : "—"}`).join(" · ")}`);
  return `<figure class="grafico-backtest">
    <figcaption>${escaparEstrategia(titulo)}</figcaption>
    <svg viewBox="0 0 ${largura} ${altura}" role="${marcadores.length ? "group" : "img"}" aria-label="${escaparEstrategia(titulo)}">
      <title>${escaparEstrategia(titulo)}</title>${grade}${eixo}${polilinhas}${leituras}${marcasCruzamento}${pontosLiberacao}${pontosGatilho}${pontosCompra}
    </svg><div class="grafico-dica" tabindex="0" hidden></div>
    <dialog class="grafico-detalhes" aria-label="Detalhes do ponto"><button type="button" class="grafico-fechar" aria-label="Fechar detalhes">×</button><div class="grafico-detalhes-conteudo"></div></dialog>
    <div class="legenda-grafico">${legenda}</div>${filtros}${complemento}
  </figure>`;
}

function instalarDicasGrafico(container) {
  for (const figura of container.querySelectorAll(".grafico-backtest")) {
    const dica = figura.querySelector(".grafico-dica");
    const dialogo = figura.querySelector(".grafico-detalhes");
    const mostrar = evento => {
      const ponto = evento.target.closest("[data-dica]");
      if (!ponto || dialogo.open) return;
      dica.innerHTML = ponto.dataset.dica;
      dica.hidden = false;
      const area = figura.getBoundingClientRect();
      const alvo = ponto.getBoundingClientRect();
      const centro = alvo.left + alvo.width / 2 - area.left;
      const meiaLargura = dica.offsetWidth / 2;
      dica.style.left = `${Math.max(meiaLargura, Math.min(area.width - meiaLargura, centro))}px`;
      const acima = alvo.top >= dica.offsetHeight;
      dica.style.top = `${acima ? alvo.top - area.top - dica.offsetHeight : alvo.bottom - area.top}px`;
    };
    figura.addEventListener("change", evento => {
      const filtro = evento.target.closest("[data-nivel-filtro]");
      if (!filtro) return;
      for (const grupo of figura.querySelectorAll(`g[data-nivel="${filtro.dataset.nivelFiltro}"]`)) {
        grupo.style.display = filtro.checked ? "" : "none";
      }
    });
    figura.addEventListener("pointerover", mostrar);
    figura.addEventListener("pointerleave", () => {
      if (!figura.contains(document.activeElement)) dica.hidden = true;
    });
    figura.addEventListener("focusin", mostrar);
    figura.addEventListener("focusout", evento => {
      if (!figura.contains(evento.relatedTarget) && !figura.matches(":hover")) dica.hidden = true;
    });
    const abrir = ponto => {
      dica.hidden = true;
      dialogo.querySelector(".grafico-detalhes-conteudo").innerHTML = ponto.dataset.detalhes;
      dialogo.showModal();
    };
    figura.addEventListener("click", evento => {
      const tempo = evento.target.closest("[data-indicador-tempo]")?.dataset.indicadorTempo;
      if (tempo) {
        for (const botao of figura.querySelectorAll("[data-indicador-tempo]")) {
          botao.setAttribute("aria-pressed", String(botao.dataset.indicadorTempo === tempo));
        }
        for (const painel of figura.querySelectorAll("[data-indicadores]")) {
          painel.hidden = painel.dataset.indicadores !== tempo;
        }
        return;
      }
      const ponto = evento.target.closest("[data-detalhes]");
      if (ponto) abrir(ponto);
      if (evento.target.closest(".grafico-fechar")) dialogo.close();
    });
    figura.addEventListener("keydown", evento => {
      if (evento.key === "Escape") {
        if (dialogo.open) {
          evento.preventDefault();
          dialogo.close();
        }
        dica.hidden = true;
        return;
      }
      const ponto = evento.target.closest("[data-detalhes]");
      if (ponto && (evento.key === "Enter" || evento.key === " ")) {
        evento.preventDefault();
        abrir(ponto);
      }
    });
  }
}

function renderizarAnaliseAgente(backtest, ativo, configAgente, erroAgente, carregando = false) {
  const dados = backtest.resultado;
  const acumulacao = dados.acumulacao;
  const moeda = valor => Number.isFinite(valor)
    ? `R$ ${valor.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—";
  const percentual = valor => Number.isFinite(valor)
    ? `${valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%` : "—";
  const diagnostico = dados.sinais === 0
    ? "Nenhum sinal de entrada foi identificado no período; este backtest não permite avaliar a eficácia da estratégia para o ativo."
    : `${dados.sinais} sinal(is) distinto(s) apareceram no período. Os retornos abaixo são observações históricas e não previsões.`;
  const horizontes = [20, 60, 120].map(periodo => {
    const item = dados.horizontes[String(periodo)];
    if (!item || !item.amostra) {
      return `<li>Em ${periodo} dias: sem amostra com histórico futuro disponível.</li>`;
    }
    return `<li>Em ${periodo} dias: ${item.positivos} de ${item.amostra} sinais positivos; retorno médio observado de ${percentual(item.retorno_medio)}.</li>`;
  }).join("");
  const resultadoPatrimonio = `Na simulação, o patrimônio final foi ${moeda(acumulacao.patrimonio_final_brl)} para ${moeda(acumulacao.total_aportado_brl)} aportados (${percentual(acumulacao.valorizacao_percentual)} de variação acumulada).`;
  const estadoAtual = dados.compra_atual === true ? "As regras de entrada estavam atendidas no último candle."
    : dados.compra_atual === false ? "As regras de entrada não estavam todas atendidas no último candle."
      : "O último candle não permitiu avaliar todas as regras de entrada.";
  const contextoAtual = renderizarContextoAgente(ativo);
  const licoes = configAgente && Array.isArray(configAgente.licoes)
    ? `<details><summary>Dez lições consideradas pelo agente</summary><ul>${configAgente.licoes.map(licao =>
      `<li><strong>${escaparEstrategia(licao.titulo)}</strong>: ${escaparEstrategia(licao.resumo)} ${escaparEstrategia(licao.aplicacao)}</li>`
    ).join("")}</ul></details>`
    : carregando
      ? "<p>Carregando as lições e a política publicadas do agente...</p>"
      : `<p>Não foi possível carregar as lições do agente: ${escaparEstrategia(erroAgente?.message || "configuração indisponível")}.</p>`;
  return `<h4>Análise do agente sobre o backtest</h4>
    <p>${diagnostico}</p><ul>${horizontes}</ul>
    <p>${resultadoPatrimonio}</p><p>${estadoAtual}</p>
    <p>Leitura descritiva, não recomendação de compra. A amostra, os custos não simulados e os regimes de mercado limitam a interpretação.</p>
    <h5>Contexto da última varredura (separado deste backtest)</h5>${contextoAtual}${licoes}`;
}

function renderizarContextoAgente(ativo) {
  if (!ativo || ativo.Status === "Dados desatualizados") {
    return "<p>A análise da última varredura está desatualizada ou indisponível e não foi tratada como avaliação atual.</p>";
  }
  if (!ativo.Agente_Analise || ativo.Agente_Analise === "—") {
    return "<p>A última varredura não trouxe uma análise do agente para este ativo.</p>";
  }
  let analise;
  try {
    analise = typeof ativo.Agente_Analise === "string"
      ? JSON.parse(ativo.Agente_Analise) : ativo.Agente_Analise;
  } catch (erro) {
    console.error("A análise do agente armazenada para o ativo é inválida.", erro);
    return "<p>A análise da última varredura está em formato inválido.</p>";
  }
  const decisao = analise.decisao === "bloqueado" ? "Bloqueado pelo filtro quantitativo"
    : analise.decisao === "revisao_manual" ? "Revisão manual"
      : "Decisão não informada";
  const alertas = [...(Array.isArray(analise.bloqueios) ? analise.bloqueios : []),
    ...(Array.isArray(analise.alertas) ? analise.alertas : [])];
  return `<p><strong>${decisao}.</strong> ${escaparEstrategia(analise.resumo || "")}</p>
    ${alertas.length ? `<ul>${alertas.map(alerta => `<li>${escaparEstrategia(alerta)}</li>`).join("")}</ul>` : ""}`;
}
