// Menu de navegação (mobile) e destaque do link ativo
document.addEventListener("DOMContentLoaded", () => {
  const botao = document.getElementById("navToggle");
  const menu = document.getElementById("navLinks");

  if (botao && menu) {
    const alternar = (aberto) => {
      menu.classList.toggle("active", aberto);
      botao.setAttribute("aria-expanded", String(aberto));
      botao.setAttribute("aria-label", aberto ? "Fechar menu" : "Abrir menu");
    };

    botao.addEventListener("click", () => alternar(!menu.classList.contains("active")));
    menu.querySelectorAll("a").forEach(link =>
      link.addEventListener("click", () => alternar(false))
    );
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") alternar(false);
    });
  }

  // Ao abrir o contato no iframe, rola suavemente até ele
  document.querySelectorAll("[data-rolar-iframe]").forEach(link =>
    link.addEventListener("click", () => {
      setTimeout(() => {
        const frame = document.getElementById("iframe-contato");
        if (frame) frame.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 300);
    })
  );

  // Números diferentes de zero na tabela de projetos ganham destaque (via CSS)
  document.querySelectorAll(".tabela-projetos td").forEach(td => {
    const valor = td.textContent.trim();
    if (valor !== "" && valor !== "0") td.classList.add("tem-valor");
  });

  // Destaca o link da página atual (ignora links com âncora, como /#contato)
  const normalizar = (caminho) =>
    decodeURIComponent(caminho).replace(/index\.html$/, "").replace(/\/$/, "");
  const atual = normalizar(location.pathname);

  document.querySelectorAll(".nav-links a").forEach(link => {
    const url = new URL(link.href, location.href);
    if (url.origin !== location.origin || url.hash) return;
    const destino = normalizar(url.pathname);
    const ativo = destino === ""
      ? atual === ""
      : atual === destino || atual.startsWith(destino + "/");
    if (ativo) {
      link.classList.add("active");
      link.setAttribute("aria-current", "page");
    }
  });
});
