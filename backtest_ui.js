let agenteBacktestConfigEmCache = null;

function renderizarBacktest(config, fonte) {
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  if (!perfis.length) return "<p>Não há estratégias ativas para testar.</p>";
  const botoes = perfis.map(perfil => `<article class="backtest-perfil">
    <h3>${escaparEstrategia(perfil.nome)}</h3>
    <p>${escaparEstrategia(perfil.descricao)}</p>
    <div class="backtest-parametros">
      <label>Capital inicial (R$)
        <input type="number" min="0" step="any" required data-backtest-capital
          value="${escaparEstrategia(config.simulacao_acumulacao?.capital_inicial_brl)}">
      </label>
      <label>Aporte mensal (R$)
        <input type="number" min="0" step="any" required data-backtest-aporte
          value="${escaparEstrategia(config.simulacao_acumulacao?.aporte_mensal_brl)}">
      </label>
    </div>
    <p class="backtest-parametros-ajuda">Altere os valores e execute novamente para simular outro cenário.</p>
    <button type="button" data-backtest-id="${escaparEstrategia(perfil.id)}"
      ${fonte ? "" : "disabled"}>Testar estratégia</button>
    <p data-backtest-status role="status" aria-live="polite"></p>
    <div data-backtest-resultado></div>
  </article>`).join("");
  return `<p>No navegador, o histórico só é carregado e calculado ao solicitar o teste.</p>${botoes}`;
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
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  container.addEventListener("click", async evento => {
    const botao = evento.target.closest("button[data-backtest-id]");
    if (!botao || botao.disabled) return;
    const perfil = perfis.find(item => item.id === botao.dataset.backtestId);
    if (!perfil) return;
    const cartao = botao.closest(".backtest-perfil");
    const status = cartao.querySelector("[data-backtest-status]");
    const resultado = cartao.querySelector("[data-backtest-resultado]");
    const campoCapital = cartao.querySelector("[data-backtest-capital]");
    const campoAporte = cartao.querySelector("[data-backtest-aporte]");
    const capital = campoCapital.valueAsNumber;
    const aporte = campoAporte.valueAsNumber;
    resultado.innerHTML = "";
    if (!Number.isFinite(capital) || capital <= 0) {
      status.textContent = "Informe um capital inicial maior que zero.";
      campoCapital.focus();
      return;
    }
    if (!Number.isFinite(aporte) || aporte < 0) {
      status.textContent = "Informe um aporte mensal igual ou maior que zero.";
      campoAporte.focus();
      return;
    }
    const configSimulacao = {
      ...config,
      simulacao_acumulacao: {
        ...config.simulacao_acumulacao,
        capital_inicial_brl: capital,
        aporte_mensal_brl: aporte
      }
    };
    botao.disabled = true;
    status.textContent = "Carregando histórico e calculando a estratégia...";
    try {
      const backtest = await Backtest.executarAtivo(fonte, ticker, perfil, configSimulacao);
      resultado.innerHTML = renderizarResultadoBacktest(backtest, perfil, configSimulacao, ativo);
      status.textContent = "Backtest concluído; atualizando a análise do agente...";
      if (typeof cartao.scrollIntoView === "function") {
        cartao.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      try {
        const carregarAgente = opcoes.carregarAgente || carregarConfigAgenteBacktest;
        const configAgente = await carregarAgente();
        const painelAgente = resultado.querySelector("[data-backtest-agente]");
        if (painelAgente) {
          painelAgente.innerHTML = renderizarAnaliseAgente(backtest, ativo, configAgente);
        }
        status.textContent = "Backtest e análise do agente concluídos.";
      } catch (erroAgente) {
        console.error("Não foi possível carregar a política do agente.", erroAgente);
        const painelAgente = resultado.querySelector("[data-backtest-agente]");
        if (painelAgente) {
          painelAgente.innerHTML = renderizarAnaliseAgente(backtest, ativo, null, erroAgente);
        }
        status.textContent = "Backtest concluído; a configuração das lições do agente não foi carregada.";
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
  const moedaCotacao = escaparEstrategia(acumulacao.moeda_cotacao);
  const ultimasCompras = acumulacao.ultimas_compras.length
    ? `<ul>${acumulacao.ultimas_compras.map(item =>
      `<li>${data(item.data)}: ${moeda(item.valor_brl)} na cotação ${quantidade(item.preco_cotacao)} ${moedaCotacao} · ${quantidade(item.unidades)} unidades</li>`
    ).join("")}</ul>`
    : "<p>Nenhuma compra executada; o capital permanece em caixa aguardando sinal.</p>";
  const insuficiente = !dados.dias_avaliaveis
    ? "<p>Histórico insuficiente para avaliar todas as etapas.</p>" : "";
  const estrategiaHtml = dados.etapas_atuais && typeof renderizarResultadoRegra === "function"
    ? renderizarEtapasBacktest(dados.etapas_atuais)
    : "<p>O motor não retornou os detalhes das regras avaliadas.</p>";
  const graficos = renderizarGraficosBacktest(backtest);
  return `<p>Histórico: ${data(backtest.inicio)} a ${data(backtest.fim)} (${backtest.periodos} candles diários).</p>
    <p>Sinais distintos: ${dados.sinais} · dias com etapas avaliáveis: ${dados.dias_avaliaveis}.</p>
    ${insuficiente}
    <h4>Estratégia testada: ${escaparEstrategia(perfil.nome)}</h4>
    <h5>Condições da estratégia no último candle</h5>
    ${estrategiaHtml}
    ${graficos}
    <div class="backtest-tabela"><table>
      <thead><tr><th>Períodos</th><th>Amostra</th><th>Retorno médio</th><th>Positivos</th></tr></thead>
      <tbody>${linhas}</tbody>
    </table></div>
    <h4>Simulação de acumulação de patrimônio</h4>
    <p>Capital inicial: ${moeda(acumulacao.capital_inicial_brl)} · aporte mensal: ${moeda(acumulacao.aporte_mensal_brl)} · total aportado: ${moeda(acumulacao.total_aportado_brl)}.</p>
    <p>Compras: ${acumulacao.compras} · investido: ${moeda(acumulacao.total_investido_brl)} · caixa final: ${moeda(acumulacao.caixa_final_brl)}.</p>
    <p>Posição final: ${moeda(acumulacao.valor_posicao_brl)} · patrimônio final: ${moeda(acumulacao.patrimonio_final_brl)}.</p>
    <p>Valorização acumulada: ${moeda(acumulacao.valorizacao_brl)} (${percentual(acumulacao.valorizacao_percentual)} sobre o total aportado).</p>
    <p>Últimas compras simuladas:</p>${ultimasCompras}
    <section class="analise-agente" data-backtest-agente aria-live="polite">
      ${renderizarAnaliseAgente(backtest, ativo, null, null, true)}
    </section>
    <p>O sinal é avaliado no fechamento e as compras ocorrem na abertura seguinte. Os aportes mensais são creditados no primeiro candle disponível do mês; o caixa aguarda uma confirmação e não rende juros. As posições são mantidas sem vendas técnicas. Compras internacionais usam a última cotação BCB anterior à abertura; a avaliação final usa a última taxa diária disponível. USD é convertido para reais e USDT é aproximado pela paridade com USD.</p>
    <p>Cada ativo é simulado separadamente com o mesmo capital; não some os resultados entre ativos. Compras consideram unidades inteiras, exceto cripto com precisão aproximada de 8 casas; lotes mínimos e regras da corretora não são reproduzidos. Custos, impostos e proventos não são simulados separadamente. Os limiares são heurísticos, não otimizados por ativo; filtros da classe não são reconstruídos e sinais podem se sobrepor. O candle diário fechado aproxima, mas não reproduz, alertas intradiários. Amostras pequenas são pouco confiáveis; resultados passados não garantem resultados futuros.</p>`;
}

function detalhesRegraBacktest(regra) {
  const estado = regra.atendida === true ? "Atendida" : regra.atendida === false ? "Não atendida" : "Indisponível";
  if (regra.tipo === "grupo") {
    const nome = regra.modo === "e" ? "Todas as condições" : "Qualquer condição";
    return `${estado}: ${nome}\n${regra.condicoes.map(detalhesRegraBacktest).join("\n")}`;
  }
  return `${estado}: ${textoRegra(regra)}`;
}

function renderizarEtapasBacktest(etapas) {
  return `<div class="etapas-backtest">${etapas.map((etapa, indice) => {
    const estado = etapa.resultado.atendida === true ? "✅" : etapa.resultado.atendida === false ? "❌" : "⚪";
    const detalhes = [etapa.descricao, etapa.exemplo ? `Exemplo: ${etapa.exemplo}` : "", detalhesRegraBacktest(etapa.resultado)]
      .filter(Boolean).join("\n");
    return `<details class="etapa-backtest">
      <summary title="${escaparEstrategia(detalhes)}">${estado} ${escaparEstrategia(etapa.nome)}${indice === etapas.length - 1 ? " (gatilho)" : ""}</summary>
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
    if (item.gatilho || item.compra) indices.add(indice);
  });
  const indicesExibidos = [...indices].sort((a, b) => a - b);
  const precos = indicesExibidos.map(indice => graficos.precos[indice]);
  const patrimonio = indicesExibidos.map(indice => graficos.patrimonio[indice]);
  const linhas = renderizarGraficoSvg(
    "Preço, gatilhos e compras simuladas",
    ["Fechamento"],
    [precos.map(item => item.valor)],
    [precos.map(item => item.gatilho), precos.map(item => item.compra)],
    precos.map(item => item.data),
    ["#2f81f7"],
    valor => valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 }),
    indicesExibidos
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
  return `<section class="graficos-backtest" aria-label="Gráficos do backtest">
    <h4>Visualização do backtest</h4>
    <p>Gatilhos marcam cada fechamento com todas as condições atendidas; sinais consecutivos contam como um sinal distinto. Compras simuladas ocorrem na abertura seguinte, quando há caixa suficiente; os marcadores usam o preço de fechamento do dia.</p>
    ${linhas}${evolucaoPatrimonial}
  </section>`;
}

function renderizarGraficoSvg(titulo, nomesSeries, series, marcadores, datas, cores, formatarValor, posicoes) {
  const largura = 760;
  const altura = 260;
  const margem = { esquerda: 78, direita: 18, topo: 22, baixo: 36 };
  const valores = series.flat().filter(Number.isFinite);
  if (!valores.length || !datas.length) return "";
  let minimo = Math.min(...valores);
  let maximo = Math.max(...valores);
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
  const grade = [0, 1, 2, 3].map(indice => {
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
    return pontos ? `<polyline points="${pontos}" fill="none" stroke="${cores[indiceSerie]}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round"/>` : "";
  }).join("");
  const pontosGatilho = (marcadores[0] || []).map((gatilho, indice) => gatilho
    ? `<circle cx="${x(indice)}" cy="${y(series[0][indice])}" r="4" class="grafico-gatilho"><title>Gatilho de compra no fechamento de ${escaparEstrategia(datas[indice])}</title></circle>`
    : "").join("");
  const pontosCompra = (marcadores[1] || []).map((compra, indice) => compra
    ? `<path d="M ${x(indice)} ${y(series[0][indice]) - 5} l -5 -8 h 10 Z" class="grafico-compra"><title>Compra simulada na abertura de ${escaparEstrategia(datas[indice])}</title></path>`
    : "").join("");
  const legenda = nomesSeries.map((nome, indice) =>
    `<span><i style="--cor-serie:${cores[indice]}"></i>${escaparEstrategia(nome)}</span>`
  ).join("") + (marcadores.length
    ? '<span><i class="legenda-gatilho"></i>Gatilho de compra</span><span><i class="legenda-compra"></i>Compra simulada</span>' : "");
  const primeiro = escaparEstrategia(datas[0]);
  const ultimo = escaparEstrategia(datas[datas.length - 1]);
  return `<figure class="grafico-backtest">
    <figcaption>${escaparEstrategia(titulo)}</figcaption>
    <svg viewBox="0 0 ${largura} ${altura}" role="img" aria-label="${escaparEstrategia(titulo)}">
      <title>${escaparEstrategia(titulo)}</title>${grade}${polilinhas}${pontosGatilho}${pontosCompra}
      <text x="${margem.esquerda}" y="${altura - 8}" class="grafico-eixo">${primeiro}</text>
      <text x="${largura - margem.direita}" y="${altura - 8}" text-anchor="end" class="grafico-eixo">${ultimo}</text>
    </svg><div class="legenda-grafico">${legenda}</div>
  </figure>`;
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
