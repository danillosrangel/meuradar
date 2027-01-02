// Ativos do painel separados pela situação do gatilho de uma estratégia.
const FILTROS_GATILHO = [
  ["compra", "🟢 Gatilho ativo"], ["preparado", "⏳ Preparados"],
  ["inativo", "Inativos"], ["sem", "Sem avaliação"], ["todos", "Todos"]
];

function classificarAtivosEstrategia(ativos, config, perfil) {
  const descrever = typeof descreverGatilho === "function"
    ? descreverGatilho : require("./estrategias_ui.js").descreverGatilho;
  const ler = typeof lerResultadosEstrategias === "function"
    ? lerResultadosEstrategias : require("./estrategias_ui.js").lerResultadosEstrategias;
  const ordem = { compra: 0, preparado: 1, inativo: 2, sem: 3 };
  return ativos.filter(ativo => config.classes[ativo.Classe]).map(ativo => {
    let resultado = null;
    try {
      resultado = ler(ativo).find(item => item.id === perfil.id && item.revisao === perfil.revisao) || null;
    } catch (erro) {
      console.error("Resultados inválidos.", ativo.Ativo, erro);
    }
    const gatilho = resultado ? descrever(resultado) : { classe: "nota", texto: "Aguardando avaliação" };
    const estado = !resultado ? "sem"
      : gatilho.classe === "estado-compra" ? "compra"
      : gatilho.classe === "estado-preparado" ? "preparado" : "inativo";
    return { ativo, classe: config.classes[ativo.Classe], gatilho, estado };
  }).sort((a, b) => ordem[a.estado] - ordem[b.estado] || a.ativo.Ativo.localeCompare(b.ativo.Ativo));
}

function renderizarAtivosEstrategia(ativos, config, perfil, filtro) {
  if (!perfil) return '<p class="nota">Salve a estratégia para ver os ativos avaliados.</p>';
  const titulo = `<h2>📋 Ativos do painel — ${escaparEstrategia(perfil.nome)}</h2>`;
  if (!perfil.ativa) {
    return `${titulo}<p class="nota">Estratégia desativada: o monitor não a avalia. Ative e salve para ver os ativos.</p>`;
  }
  const itens = classificarAtivosEstrategia(ativos, config, perfil);
  const total = estado => estado === "todos" ? itens.length : itens.filter(item => item.estado === estado).length;
  const escolhido = filtro || (total("compra") ? "compra" : total("preparado") ? "preparado" : "todos");
  const chips = FILTROS_GATILHO.map(([id, rotulo]) =>
    `<button type="button" class="chip${id === escolhido ? " ativo" : ""}" data-filtro-gatilho="${id}" aria-pressed="${id === escolhido}">${rotulo} (${total(id)})</button>`
  ).join("");
  const linhas = itens.filter(item => escolhido === "todos" || item.estado === escolhido).map(({ ativo, classe, gatilho }) => {
    const data = /^\d{4}-\d{2}-\d{2}$/.test(ativo.Data_Dados || "")
      ? ativo.Data_Dados.split("-").reverse().join("/") : "—";
    const url = `ativo.html?classe=${encodeURIComponent(ativo.Classe)}&ativo=${encodeURIComponent(ativo.Ativo)}`;
    return `<tr><td><a href="${url}">${escaparEstrategia(ativo.Ativo)}</a></td>
      <td>${escaparEstrategia(classe.nome)}</td>
      <td>${escaparEstrategia(formatarValorIndicador(ativo.Preco))}</td>
      <td><span class="${gatilho.classe}">${escaparEstrategia(gatilho.texto)}</span></td>
      <td>${data}${ativo.Teste_Em ? ' <span title="Atualizado pelo seu teste neste navegador">🧪</span>' : ""}</td></tr>`;
  }).join("");
  return `${titulo}<div class="chips">${chips}</div>
    ${linhas ? `<div class="tabela-rolagem"><table><thead><tr><th>Ativo</th><th>Classe</th><th>Cotação</th><th>Gatilho</th><th>Dados de</th></tr></thead><tbody>${linhas}</tbody></table></div>`
    : '<p class="nota">Nenhum ativo nesta situação.</p>'}
    <p><a href="index.html">Ver no painel →</a></p>`;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { classificarAtivosEstrategia, renderizarAtivosEstrategia };
}
