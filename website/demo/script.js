// Controlled Demo Store State
let cart = [];
let appliedCoupon = null;
let discountAmount = 0;

function formatMoney(amount) {
  const sign = amount < 0 ? "-" : "";
  return `${sign}$${Math.abs(amount).toFixed(2)}`;
}

function getSubtotal() {
  return cart.reduce((sum, item) => sum + item.price * item.qty, 0);
}

function addToCart(id, name, price) {
  const existing = cart.find((item) => item.id === id);
  if (existing) {
    existing.qty += 1;
  } else {
    cart.push({ id, name, price, qty: 1 });
  }

  // Recalculate percentage discount if coupon was already active
  if (appliedCoupon === "SAVE20") {
    discountAmount = getSubtotal() * 0.2;
  }

  document.getElementById("checkout-status").textContent = "";
  renderCart();
}

function updateQuantity(id, delta) {
  const item = cart.find((entry) => entry.id === id);
  if (!item) return;

  // INTENTIONAL BUG 2: Does not clamp qty >= 1 or remove item when qty reaches 0,
  // allowing 0 or negative quantities and negative line totals.
  item.qty += delta;

  if (appliedCoupon === "SAVE20") {
    discountAmount = getSubtotal() * 0.2;
  }

  renderCart();
}

function removeFromCart(id) {
  cart = cart.filter((item) => item.id !== id);

  // INTENTIONAL BUG 1: Forgets to recalculate or clear `discountAmount` when an item is removed.
  // The stale discountAmount from the previous subtotal remains applied!
  renderCart();
}

function applyCoupon() {
  const input = document.getElementById("coupon-input");
  const statusEl = document.getElementById("coupon-status");
  const code = input.value.trim().toUpperCase();

  if (code === "SAVE20") {
    appliedCoupon = "SAVE20";
    discountAmount = getSubtotal() * 0.2;
    statusEl.textContent = "Coupon SAVE20 applied (20% off).";
    statusEl.className = "status-text";
  } else {
    appliedCoupon = null;
    discountAmount = 0;
    statusEl.textContent = "Invalid coupon code.";
    statusEl.className = "status-text status-error";
  }

  renderCart();
}

function checkout() {
  const statusEl = document.getElementById("checkout-status");

  // INTENTIONAL BUG 3: Allows checkout even when cart is empty.
  statusEl.textContent = "Order confirmed! Thank you for shopping at TechMart.";
  statusEl.className = "status-text";
}

function renderCart() {
  const cartItemsEl = document.getElementById("cart-items");

  if (cart.length === 0) {
    cartItemsEl.innerHTML = '<p class="empty-msg">Your cart is empty.</p>';
  } else {
    cartItemsEl.innerHTML = cart
      .map(
        (item) => `
        <div class="cart-item" data-item-id="${item.id}">
          <div class="cart-item-info">
            <div class="cart-item-name">${item.name}</div>
            <div class="cart-item-price">$${item.price.toFixed(2)} x ${item.qty} = ${formatMoney(item.price * item.qty)}</div>
          </div>
          <div class="cart-item-controls">
            <button
              id="dec-${item.id}"
              class="btn btn-small"
              aria-label="Decrease quantity of ${item.name}"
              onclick="updateQuantity('${item.id}', -1)"
            >-</button>
            <span id="qty-${item.id}" class="qty-value">${item.qty}</span>
            <button
              id="inc-${item.id}"
              class="btn btn-small"
              aria-label="Increase quantity of ${item.name}"
              onclick="updateQuantity('${item.id}', 1)"
            >+</button>
            <button
              id="remove-${item.id}"
              class="btn btn-remove"
              aria-label="Remove ${item.name}"
              onclick="removeFromCart('${item.id}')"
            >Remove</button>
          </div>
        </div>
      `
      )
      .join("");
  }

  const subtotal = getSubtotal();
  const total = subtotal - discountAmount;

  document.getElementById("subtotal-value").textContent = formatMoney(subtotal);
  document.getElementById("discount-value").textContent = `-${formatMoney(discountAmount)}`;
  document.getElementById("total-value").textContent = formatMoney(total);
}
