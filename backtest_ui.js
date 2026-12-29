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
    if (backtest.versao !== 1 || !Array.isArray(backtest.resultados)) {
      throw new Error("Formato de backtest inválido.");
    }
  } catch (erro) {
    console.error("Erro ao ler o backtest.", erro);
    return "<p>Não foi possível ler o backtest. Aguarde uma nova varredura.</p>";
  }
  const percentual = valor => Number.isFinite(valor)
    ? `${valor.toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%` : "—";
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
    const operacoes = resultado.operacoes;
    const positivas = operacoes.fechadas ? percentual(operacoes.positivas / operacoes.fechadas * 100) : "—";
    const posicao = operacoes.posicao_aberta
      ? `<p>Posição simulada aberta desde ${data(operacoes.posicao_aberta.data_entrada)}: ${percentual(operacoes.posicao_aberta.retorno_aberto)} até o último fechamento.</p>`
      : "";
    const pendente = operacoes.ordem_pendente
      ? `<p>Ordem de ${operacoes.ordem_pendente === "comprar" ? "compra" : "venda"} aguardando a próxima abertura.</p>` : "";
    const saida = operacoes.saida_disponivel
      ? `<p>Saída: K diário cruza abaixo de D e RSI diário cai, mesmo que os pré-requisitos permaneçam positivos.</p>
        <p>Operações encerradas: ${operacoes.fechadas} · positivas: ${positivas} · retorno médio: ${percentual(operacoes.retorno_medio)}.</p>${posicao}${pendente}`
      : "<p>Simulação de saída indisponível para esta estratégia.</p>";
    const historico = operacoes.ultimas.length ? `<ul>${operacoes.ultimas.map(item =>
      `<li>${data(item.data_entrada)} a ${data(item.data_saida)}: ${percentual(item.retorno)}</li>`
    ).join("")}</ul>` : "";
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
      <h4>Simulação de compra e venda</h4>
      ${saida}${historico}
    </article>`;
  }).join("");
  return `<p>Histórico disponível: ${data(backtest.inicio)} a ${data(backtest.fim)} (${backtest.periodos} candles diários).</p>
    <p>O sinal é avaliado no fechamento; compra e venda são simuladas na abertura seguinte. Os períodos são contados a partir da entrada: pregões em bolsa e dias em cripto. Dados indisponíveis não causam venda.</p>
    <p>Resultados brutos, sem custos ou proventos simulados separadamente. Preços e ajustes dependem do provedor. As regras atuais são aplicadas ao histórico disponível; filtros da classe não são reconstituídos e os sinais podem se sobrepor. O candle diário fechado aproxima, mas não reproduz, alertas intradiários. Amostras pequenas são pouco confiáveis; resultados passados não garantem resultados futuros.</p>
    ${itens}`;
}
