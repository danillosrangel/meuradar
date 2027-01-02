// Resultados de testes de estratégia feitos no navegador, sobrepostos ao painel publicado
// até que uma varredura mais recente do monitor os substitua.
const CHAVE_TESTES = "resultados-teste:v1";

function lerTestes(armazenamento) {
  try {
    return JSON.parse(armazenamento.getItem(CHAVE_TESTES)) || {};
  } catch (erro) {
    console.error("Testes salvos inválidos.", erro);
    return {};
  }
}

function salvarResultadoTeste(fonte, ticker, perfil, backtest, armazenamento = localStorage) {
  const compra = backtest.resultado.compra_atual;
  const ultimoSinal = compra ? [...backtest.graficos.precos].reverse().find(item => item.gatilho) : null;
  const testes = lerTestes(armazenamento);
  const chave = `${fonte}|${ticker}`;
  testes[chave] = {
    ...testes[chave],
    [perfil.id]: {
      id: perfil.id, revisao: perfil.revisao, nome: perfil.nome, compra,
      etapas: backtest.resultado.etapas_atuais,
      ativado_em: ultimoSinal?.data || null,
      data_dados: backtest.fim,
      testado_em: new Date().toISOString()
    }
  };
  armazenamento.setItem(CHAVE_TESTES, JSON.stringify(testes));
}

function statusDosResultados(resultados, config, encadear) {
  const rotulos = config.sinais_entrada.rotulos;
  const compra = resultados.some(item => item.compra);
  const preparado = resultados.some(item => item.etapas.length > 1 &&
    encadear(item.etapas).slice(0, -1).every(({ etapa }) => etapa.resultado.atendida === true));
  if ((compra || preparado) && resultados.some(item => item.bloqueio_agente?.length)) {
    return "⛔ BLOQUEADO PELO AGENTE";
  }
  return compra ? rotulos.compra_mtf : preparado ? rotulos.aguardando_gatilho : rotulos.sem_sinal;
}

function aplicarResultadosTeste(ativos, config, armazenamento = localStorage) {
  const testes = lerTestes(armazenamento);
  if (!Object.keys(testes).length) return ativos;
  const encadear = typeof encadearEtapas === "function"
    ? encadearEtapas : require("./estrategias_ui.js").encadearEtapas;
  const perfis = (config.estrategias || []).filter(perfil => perfil.ativa);
  for (const ativo of ativos) {
    const doAtivo = testes[`${config.classes[ativo.Classe]?.fonte}|${ativo.Ativo}`];
    if (!doAtivo) continue;
    let resultados;
    try {
      resultados = JSON.parse(ativo.Resultados_Estrategias || "[]");
    } catch (_) {
      resultados = [];
    }
    if (!Array.isArray(resultados)) resultados = [];
    // O monitor grava os momentos no horário de Brasília.
    const avaliadoEm = Date.parse(`${ativo.Avaliado_Em}:00-03:00`) || 0;
    const desatualizado = ativo.Status === "Dados desatualizados";
    const dataPainel = /^\d{4}-/.test(ativo.Data_Dados || "") ? ativo.Data_Dados : "";
    let aplicado = null;
    for (const perfil of perfis) {
      const teste = doAtivo[perfil.id];
      if (!teste || teste.revisao !== perfil.revisao || teste.data_dados < dataPainel) continue;
      const posicao = resultados.findIndex(item => item.id === perfil.id && item.revisao === perfil.revisao);
      const atual = resultados[posicao];
      if (atual && !desatualizado && Date.parse(teste.testado_em) <= avaliadoEm) continue;
      const novo = {
        ...teste,
        bloqueio_agente: atual?.bloqueio_agente,
        ativado_em: teste.compra
          ? (atual?.compra && atual.ativado_em) || teste.ativado_em : atual?.ativado_em,
        desativado_em: teste.compra ? null
          : atual?.compra ? teste.data_dados : atual?.desativado_em
      };
      if (posicao >= 0) resultados[posicao] = novo;
      else resultados.push(novo);
      aplicado = teste;
    }
    if (!aplicado) continue;
    const vigentes = resultados.filter(item =>
      perfis.some(perfil => perfil.id === item.id && perfil.revisao === item.revisao));
    ativo.Resultados_Estrategias = JSON.stringify(resultados);
    ativo.Status = statusDosResultados(vigentes, config, encadear);
    ativo.Data_Dados = aplicado.data_dados;
    ativo.Teste_Em = aplicado.testado_em;
  }
  return ativos;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { salvarResultadoTeste, aplicarResultadosTeste, CHAVE_TESTES };
}
