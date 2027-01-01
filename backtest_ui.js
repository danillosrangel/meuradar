function renderizarBacktest(config, fonte) {
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  if (!perfis.length) return "<p>Não há estratégias ativas para testar.</p>";
  const botoes = perfis.map(perfil => `<article class="backtest-perfil">
    <h3>${escaparEstrategia(perfil.nome)}</h3>
    <p>${escaparEstrategia(perfil.descricao)}</p>
    <button type="button" data-backtest-id="${escaparEstrategia(perfil.id)}"
      ${fonte ? "" : "disabled"}>Testar estratégia</button>
    <p data-backtest-status role="status" aria-live="polite"></p>
    <div data-backtest-resultado></div>
  </article>`).join("");
  return `<p>No navegador, o histórico só é carregado e calculado ao solicitar o teste.</p>${botoes}`;
}

function iniciarBacktestAtivo(container, fonte, ticker, config) {
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  container.addEventListener("click", async evento => {
    const botao = evento.target.closest("button[data-backtest-id]");
    if (!botao || botao.disabled) return;
    const perfil = perfis.find(item => item.id === botao.dataset.backtestId);
    if (!perfil) return;
    const cartao = botao.closest(".backtest-perfil");
    const status = cartao.querySelector("[data-backtest-status]");
    const resultado = cartao.querySelector("[data-backtest-resultado]");
    botao.disabled = true;
    status.textContent = "Carregando histórico e calculando a estratégia...";
    resultado.innerHTML = "";
    try {
      const backtest = await Backtest.executarAtivo(fonte, ticker, perfil, config);
      resultado.innerHTML = renderizarResultadoBacktest(backtest);
      status.textContent = "Backtest concluído.";
    } catch (erro) {
      console.error("Erro ao executar o backtest sob demanda.", erro);
      status.textContent = `Não foi possível executar o backtest: ${erro.message}`;
    } finally {
      botao.disabled = false;
    }
  });
}

function renderizarResultadoBacktest(backtest) {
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
  return `<p>Histórico: ${data(backtest.inicio)} a ${data(backtest.fim)} (${backtest.periodos} candles diários).</p>
    <p>Sinais: ${dados.sinais} · dias com etapas avaliáveis: ${dados.dias_avaliaveis}.</p>
    ${insuficiente}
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
    <p>O sinal é avaliado no fechamento e as compras ocorrem na abertura seguinte. Os aportes mensais são creditados no primeiro candle disponível do mês; o caixa aguarda uma confirmação e não rende juros. As posições são mantidas sem vendas técnicas. Compras internacionais usam a última cotação BCB anterior à abertura; a avaliação final usa a última taxa diária disponível. USD é convertido para reais e USDT é aproximado pela paridade com USD.</p>
    <p>Cada ativo é simulado separadamente com o mesmo capital; não some os resultados entre ativos. Compras consideram unidades inteiras, exceto cripto com precisão aproximada de 8 casas; lotes mínimos e regras da corretora não são reproduzidos. Custos, impostos e proventos não são simulados separadamente. Os limiares são heurísticos, não otimizados por ativo; filtros da classe não são reconstruídos e sinais podem se sobrepor. O candle diário fechado aproxima, mas não reproduz, alertas intradiários. Amostras pequenas são pouco confiáveis; resultados passados não garantem resultados futuros.</p>`;
}
