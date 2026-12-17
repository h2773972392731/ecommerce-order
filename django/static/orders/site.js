const entry = document.querySelector("[data-order-form]");
if (entry) {
  const total = entry.querySelector('[name="lines-TOTAL_FORMS"]');
  const add = entry.querySelector("[data-add-line]");
  const template = entry.querySelector("[data-empty-line]");
  const lines = entry.querySelector("[data-lines]");

  function enableProductSearch(line) {
    const picker = line.querySelector("[data-product-picker]");
    const search = picker.querySelector("[data-product-search]");
    const status = picker.querySelector("[data-product-status]");
    const results = picker.querySelector("[data-product-results]");
    const sku = line.querySelector('[name$="-sku"]');
    const name = line.querySelector("[data-product-name]");
    const selection = line.querySelector('[name$="-catalog_selection"]');
    const quantity = line.querySelector('[name$="-quantity"]');
    let pending;
    let timer;

    function clearResults() {
      clearTimeout(timer);
      pending?.abort();
      results.replaceChildren();
      results.hidden = true;
      status.textContent = "";
    }

    async function findProducts() {
      const query = search.value.trim();
      clearResults();
      if (!query) return;

      const request = new AbortController();
      pending = request;
      status.textContent = "正在搜索…";
      try {
        const params = new URLSearchParams({q: query});
        const response = await fetch(`${entry.dataset.productOptionsUrl}?${params}`, {
          signal: request.signal,
        });
        if (!response.ok) throw new Error("商品查询失败");
        const {items, has_more} = await response.json();
        if (request.signal.aborted) return;
        for (const item of items) {
          const option = document.createElement("li");
          const button = document.createElement("button");
          button.type = "button";
          button.textContent = item.name ? `${item.sku} · ${item.name}` : item.sku;
          button.addEventListener("click", () => {
            sku.value = item.sku;
            name.value = item.name;
            selection.value = item.selection;
            search.value = "";
            clearResults();
            status.textContent = `已选择 ${item.name || item.sku}`;
            quantity.focus();
          });
          option.append(button);
          results.append(option);
        }
        results.hidden = items.length === 0;
        status.textContent = items.length
          ? (has_more ? "请从下方选择，或缩小搜索范围。" : "请从下方选择商品。")
          : "没有匹配的商品。";
      } catch {
        if (!request.signal.aborted) status.textContent = "商品查询暂不可用，请重试。";
      }
    }

    search.addEventListener("input", event => {
      clearResults();
      if (!event.isComposing) timer = setTimeout(findProducts, 250);
    });
    search.addEventListener("keydown", event => {
      if (event.isComposing) return;
      if (event.key === "Enter") {
        event.preventDefault();
        findProducts();
      }
    });
    picker.addEventListener("keydown", event => {
      if (event.key === "Escape" && !results.hidden) {
        event.preventDefault();
        search.focus();
        clearResults();
      }
    });
    picker.hidden = false;
  }

  lines.querySelectorAll("[data-order-line]").forEach(enableProductSearch);
  add.disabled = Number(total.value) >= 20;
  add.addEventListener("click", () => {
    const index = Number(total.value);
    if (index >= 20) return;
    const newLine = template.innerHTML.replaceAll("__prefix__", String(index));
    lines.insertAdjacentHTML("beforeend", newLine);
    total.value = String(index + 1);
    const line = lines.lastElementChild;
    enableProductSearch(line);
    line.querySelector("[data-product-search]").focus();
    add.disabled = Number(total.value) >= 20;
  });
}

const assistant = document.querySelector("[data-assistant-form]");
if (assistant) {
  const question = assistant.querySelector("textarea");
  assistant.querySelectorAll("[data-example]").forEach(button => {
    button.addEventListener("click", () => {
      question.value = button.dataset.example;
      question.focus();
    });
  });
  assistant.addEventListener("submit", () => {
    const submit = assistant.querySelector('[type="submit"]');
    submit.disabled = true;
    submit.textContent = "查询中…";
  });
}
