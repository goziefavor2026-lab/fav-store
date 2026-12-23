const currencySelect = document.querySelector("#currency");
const productGrid = document.querySelector("#product-grid");
const statusMessage = document.querySelector("#status-message");
const cartDrawer = document.querySelector("#cart-drawer");
const drawerBackdrop = document.querySelector("#drawer-backdrop");
const cartItemsElement = document.querySelector("#cart-items");
const cart = new Map();
let products = [];
let activeCurrency = "USD";
let toastTimer;

const artClasses = {
  "canvas-tote": ["art-tote", "object-tote"],
  "ceramic-mug": ["art-mug", "object-mug"],
  "desk-lamp": ["art-lamp", "object-lamp"],
};

function formatPrice(value, currency) {
  return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(Number(value));
}

function showToast(message) {
  const toast = document.querySelector("#toast");
  toast.textContent = message;
  toast.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 4200);
}

function productArt(productId, compact = false) {
  const [background, object] = artClasses[productId] || ["art-tote", "object-tote"];
  return `<div class="${compact ? "cart-thumb" : `product-art ${background}`}"><span class="object ${object}"></span>${compact ? "" : '<span class="product-badge">Made for keeps</span>'}</div>`;
}

function renderProducts() {
  productGrid.innerHTML = products.map((product) => `
    <article class="product-card">
      ${productArt(product.id)}
      <div class="product-info">
        <div><h3>${product.name}</h3><p>Designed for the everyday</p></div>
        <span class="product-price">${formatPrice(product.price, product.currency)}</span>
      </div>
      <button class="add-button" type="button" data-add="${product.id}">Add to bag <span aria-hidden="true">+</span></button>
    </article>
  `).join("");
}

async function loadProducts(currency, announceFailure = true) {
  productGrid.innerHTML = '<p class="loading-message">Gathering the good things…</p>';
  try {
    const response = await fetch(`/products?currency=${encodeURIComponent(currency)}`);
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Prices are temporarily unavailable.");
    products = data.products;
    activeCurrency = currency;
    statusMessage.hidden = true;
    renderProducts();
    renderCart();
  } catch (error) {
    if (currency !== "USD") {
      currencySelect.value = activeCurrency;
      if (announceFailure) showToast(`Could not load ${currency} prices. Showing ${activeCurrency} instead.`);
      await loadProducts(activeCurrency, false);
      return;
    }
    productGrid.innerHTML = '<p class="loading-message">The collection is taking a moment. Please refresh to try again.</p>';
    statusMessage.textContent = error.message;
    statusMessage.hidden = false;
  }
}

function renderCart() {
  const count = [...cart.values()].reduce((sum, quantity) => sum + quantity, 0);
  document.querySelector("#bag-count").textContent = count;
  document.querySelector("#drawer-count").textContent = `(${count})`;
  document.querySelector("#cart-empty").hidden = count > 0;
  document.querySelector("#cart-summary").hidden = count === 0;
  document.querySelector("#checkout").disabled = false;
  const productById = new Map(products.map((product) => [product.id, product]));
  cartItemsElement.innerHTML = [...cart.entries()].map(([id, quantity]) => {
    const product = productById.get(id);
    if (!product) return "";
    return `
      <article class="cart-line">
        ${productArt(id, true)}
        <div>
          <h3>${product.name}</h3>
          <p>${formatPrice(product.price, product.currency)} each</p>
          <div class="quantity-control">
            <button type="button" aria-label="Decrease quantity" data-quantity="${id}" data-change="-1">−</button>
            <span>${quantity}</span>
            <button type="button" aria-label="Increase quantity" data-quantity="${id}" data-change="1">+</button>
            <button class="remove-item" type="button" data-remove="${id}">Remove</button>
          </div>
        </div>
        <span class="line-total">${formatPrice(Number(product.price) * quantity, product.currency)}</span>
      </article>
    `;
  }).join("");
  const total = [...cart.entries()].reduce((sum, [id, quantity]) => {
    const product = productById.get(id);
    return sum + (product ? Number(product.price) * quantity : 0);
  }, 0);
  document.querySelector("#cart-total").textContent = formatPrice(total, activeCurrency);
}

function openCart() {
  cartDrawer.hidden = false;
  drawerBackdrop.hidden = false;
  document.body.style.overflow = "hidden";
  document.querySelector("#close-cart").focus();
}

function closeCart() {
  cartDrawer.hidden = true;
  drawerBackdrop.hidden = true;
  document.body.style.overflow = "";
  document.querySelector("#open-cart").focus();
}

productGrid.addEventListener("click", (event) => {
  const button = event.target.closest("[data-add]");
  if (!button) return;
  const id = button.dataset.add;
  cart.set(id, (cart.get(id) || 0) + 1);
  renderCart();
  showToast(`${products.find((product) => product.id === id).name} added to your bag.`);
});

cartItemsElement.addEventListener("click", (event) => {
  const quantityButton = event.target.closest("[data-quantity]");
  const removeButton = event.target.closest("[data-remove]");
  if (quantityButton) {
    const id = quantityButton.dataset.quantity;
    const quantity = (cart.get(id) || 0) + Number(quantityButton.dataset.change);
    if (quantity <= 0) cart.delete(id);
    else cart.set(id, Math.min(quantity, 20));
    renderCart();
  }
  if (removeButton) {
    cart.delete(removeButton.dataset.remove);
    renderCart();
  }
});

currencySelect.addEventListener("change", () => loadProducts(currencySelect.value));
document.querySelector("#open-cart").addEventListener("click", openCart);
document.querySelector("#close-cart").addEventListener("click", closeCart);
document.querySelector("#keep-browsing").addEventListener("click", closeCart);
drawerBackdrop.addEventListener("click", closeCart);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !cartDrawer.hidden) closeCart();
});

document.querySelector("#checkout").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  if (cart.size === 0 || button.disabled) return;
  button.disabled = true;
  button.textContent = "Preparing secure checkout…";
  try {
    const response = await fetch("/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        currency: activeCurrency,
        items: [...cart.entries()].map(([product_id, quantity]) => ({ product_id, quantity })),
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Checkout could not be started.");
    window.location.assign(data.bitcoin_checkout_url);
  } catch (error) {
    showToast(error.message);
    button.disabled = false;
    button.innerHTML = 'Continue to secure checkout <span aria-hidden="true">↗</span>';
  }
});

loadProducts(activeCurrency);
