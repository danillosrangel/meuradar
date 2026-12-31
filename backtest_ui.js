function renderizarBacktest(ativo, config) {
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  if (!perfis.length) return "<p>Não há estratégias ativas para testar.</p>";
  if (ativo.Backtest_Erro && ativo.Backtest_Erro !== "—") {
    return `<p>${escaparEstrategia(ativo.Backtest_Erro)}</p>`;
  }
  if (!ativo.Resultados_Backtest || ativo.Resultados_Backtest === "—") {
    return "<p>Backtest ainda não disponível; aguardando a próxima varredura.</p>";
  }
  let backtest;
  try {
    backtest = JSON.parse(ativo.Resultados_Backtest);
    if (backtest.versao !== 2) {
      return "<p>Backtest anterior à simulação de acumulação; aguardando nova varredura.</p>";
    }
    if (!Array.isArray(backtest.resultados) || backtest.resultados.some(item =>
          !item || !item.acumulacao || !Array.isArray(item.acumulacao.ultimas_compras)
          || !["BRL", "USD", "USDT"].includes(item.acumulacao.moeda_cotacao))) {
      throw new Error("Formato de backtest inválido.");
    }
  } catch (erro) {
    console.error("Erro ao ler o backtest.", erro);
    return "<p>Não foi possível ler o backtest. Aguarde uma nova varredura.</p>";
  }
  const percentual = valor => Number.isFinite(valor)
    ? `${valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%` : "—";
  const moeda = valor => Number.isFinite(valor)
    ? `R$ ${valor.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "—";
  const quantidade = valor => Number.isFinite(valor)
    ? valor.toLocaleString("pt-BR", { maximumFractionDigits: 8 }) : "—";
  const data = valor => typeof valor === "string" && /^\d{4}-\d{2}-\d{2}$/.test(valor)
    ? valor.split("-").reverse().join("/") : "—";
  const itens = perfis.map(perfil => {
    const resultado = backtest.resultados.find(item => item.id === perfil.id && item.revisao === perfil.revisao);
    if (!resultado) return `<p>${escaparEstrategia(perfil.nome)}: aguardando backtest atualizado.</p>`;
    const linhas = [20, 60, 120].map(periodos => {
      const item = resultado.horizontes[String(periodos)];
      const positivos = item.amostra ? percentual(item.positivos / item.amostra * 100) : "—";
      return `<tr><td>${periodos}</td><td>${item.amostra}</td><td>${percentual(item.retorno_medio)}</td><td>${positivos}</td></tr>`;
    }).join("");
    const acumulacao = resultado.acumulacao;
    if (!acumulacao) throw new Error("Resultado sem simulação de acumulação.");
    const moedaCotacao = escaparEstrategia(acumulacao.moeda_cotacao);
    const ultimasCompras = acumulacao.ultimas_compras.length
      ? `<ul>${acumulacao.ultimas_compras.map(item =>
        `<li>${data(item.data)}: ${moeda(item.valor_brl)} na cotação ${quantidade(item.preco_cotacao)} ${moedaCotacao} · ${quantidade(item.unidades)} unidades</li>`
      ).join("")}</ul>`
      : "<p>Nenhuma compra executada; o capital permanece em caixa aguardando sinal.</p>";
    const insuficiente = !resultado.dias_avaliaveis
      ? "<p>Histórico insuficiente para avaliar todas as etapas.</p>" : "";
    return `<article class="backtest-perfil">
      <h3>${escaparEstrategia(perfil.nome)}</h3>
      <p>Sinais: ${resultado.sinais} · dias com etapas avaliáveis: ${resultado.dias_avaliaveis}.</p>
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
    </article>`;
  }).join("");
  return `<p>Histórico disponível: ${data(backtest.inicio)} a ${data(backtest.fim)} (${backtest.periodos} candles diários).</p>
    <p>O sinal é avaliado no fechamento e as compras ocorrem na abertura seguinte. O capital inicial e os aportes mensais, creditados no primeiro candle disponível do mês, aguardam caixa até uma confirmação; as posições são mantidas sem vendas técnicas. Para compras, usa-se a última cotação BCB anterior à abertura; a avaliação final usa a última taxa diária disponível. USD é convertido para reais e USDT é aproximado pela paridade com USD.</p>
    <p>Cada ativo é simulado separadamente com o mesmo capital e aportes; não some resultados entre ativos. Caixa não rende juros. A compra considera unidades inteiras, exceto cripto com precisão aproximada de 8 casas; lotes mínimos e regras específicas da corretora não são reproduzidos. Custos, impostos e proventos não são simulados separadamente. Os limiares são heurísticos, não otimizados por ativo; filtros da classe não são reconstituídos e os sinais podem se sobrepor. O candle diário fechado aproxima, mas não reproduz, alertas intradiários. Amostras pequenas são pouco confiáveis; resultados passados não garantem resultados futuros.</p>
    ${itens}`;
}
