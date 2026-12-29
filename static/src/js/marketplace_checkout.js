/** @odoo-module **/

// Stripe Payment Element checkout for deck purchases (euros).
// Payment Element shows every method enabled in the Stripe dashboard
// (card, MB Way, PayPal, wallets...); async methods are excluded
// server-side. Redirect methods return to this page with
// ?payment_intent=...&redirect_status=... which we confirm below.

async function jsonRpc(route, params) {
  const resp = await fetch(route, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ jsonrpc: "2.0", method: "call", params, id: Date.now() }),
  });
  const data = await resp.json();
  if (data.error) throw new Error(data.error.data?.message || data.error.message || "RPC error");
  return data.result;
}

document.addEventListener("DOMContentLoaded", async () => {
  const form = document.getElementById("marketplace-checkout");
  if (!form) return;

  const deckId = form.getAttribute("data-deck-id");
  const statusEl = document.getElementById("payment-status");
  const payBtn = document.getElementById("pay-btn");
  const publishableKey =
    document.getElementById("stripe-publishable-key")?.value ||
    window.ODOO_STRIPE_PUBLISHABLE_KEY ||
    null;

  const showError = (msg) => {
    statusEl.style.display = "block";
    statusEl.className = "alert alert-danger";
    statusEl.textContent = msg;
  };

  if (!publishableKey) {
    showError("Stripe is not configured.");
    payBtn.disabled = true;
    return;
  }
  const stripe = Stripe(publishableKey);

  // Return from a redirect method (PayPal, MB Way, 3DS...).
  const params = new URLSearchParams(window.location.search);
  const returnedIntent = params.get("payment_intent");
  if (returnedIntent) {
    try {
      const confirm = await jsonRpc("/marketplace/payment_intent/confirm", {
        payment_intent_id: returnedIntent,
      });
      if (confirm.success && confirm.redirect_url) {
        window.location.href = confirm.redirect_url;
        return;
      }
      showError(confirm.error || "Payment not completed yet.");
    } catch (err) {
      showError(err.message || String(err));
    }
  }

  // Payment Element needs the client secret up front.
  let clientSecret;
  try {
    const created = await jsonRpc("/marketplace/payment_intent/create", {
      deck_id: deckId,
    });
    if (!created.success) throw new Error(created.error || "Failed to create payment intent");
    clientSecret = created.client_secret;
  } catch (err) {
    showError(err.message || String(err));
    payBtn.disabled = true;
    return;
  }

  const elements = stripe.elements({ clientSecret });
  elements.create("payment").mount("#card-element");

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    payBtn.disabled = true;
    try {
      const { error, paymentIntent } = await stripe.confirmPayment({
        elements,
        confirmParams: {
          return_url: window.location.origin + "/deck/" + deckId + "/buy",
        },
        redirect: "if_required",
      });
      if (error) throw new Error(error.message);
      if (paymentIntent) {
        const confirm = await jsonRpc("/marketplace/payment_intent/confirm", {
          payment_intent_id: paymentIntent.id,
        });
        if (confirm.success && confirm.redirect_url) {
          window.location.href = confirm.redirect_url;
          return;
        }
        throw new Error(confirm.error || "Payment confirmation failed");
      }
    } catch (err) {
      showError(err.message || String(err));
      payBtn.disabled = false;
    }
  });
});
