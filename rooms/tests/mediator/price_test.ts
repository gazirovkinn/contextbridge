// v7: the deal-room price parser and comparison (code only, never a model).
import { assertEquals } from "./_assert.ts";
import { comparePrices, mentionsMoney, parsePrice } from "../../mediator/price.ts";

const ok = (raw: string) => {
  const p = parsePrice(raw);
  return p.ok ? `${p.amount} ${p.currency}` : `no:${p.reason}`;
};

Deno.test("price parser: symbols, codes, words and thousands separators", () => {
  assertEquals(ok("4800 EUR"), "4800 EUR");
  assertEquals(ok("At most 4,800 EUR."), "4800 EUR");
  assertEquals(ok("€4.800"), "4800 EUR");
  assertEquals(ok("3 950 €"), "3950 EUR");
  assertEquals(ok("3\u202f950 €"), "3950 EUR");
  assertEquals(ok("CHF 12'500"), "12500 CHF");
  assertEquals(ok("$2,500"), "2500 USD");
  assertEquals(ok("US$ 1,234.50"), "1234.5 USD");
  assertEquals(ok("1.234,50 eur"), "1234.5 EUR");
  assertEquals(ok("950.5 GBP"), "950.5 GBP");
  assertEquals(ok("£700"), "700 GBP");
  assertEquals(ok("1200 dollars"), "1200 USD");
  assertEquals(ok("2000EUR"), "2000 EUR");
  assertEquals(ok("1,000,000 JPY"), "1000000 JPY");
});

Deno.test("price parser: unknown, ranges, several numbers, no currency, several currencies, multipliers", () => {
  assertEquals(ok("unknown"), "no:unknown");
  assertEquals(ok("Unknown, maybe 500 EUR"), "no:unknown");
  assertEquals(ok(""), "no:unknown");
  assertEquals(parsePrice("500 EUR", true).ok, false); // marked unknown by the agent
  assertEquals(ok("4000-5000 EUR"), "no:several_numbers");
  assertEquals(ok("between 4,000 and 5,000 EUR"), "no:several_numbers");
  assertEquals(ok("5000 EUR for 3 months"), "no:several_numbers");
  assertEquals(ok("about 5000"), "no:no_currency");
  assertEquals(ok("no idea"), "no:no_number");
  assertEquals(ok("5000 EUR or $5500"), "no:several_numbers");
  assertEquals(ok("5000 EUR (USD is fine)"), "no:several_currencies");
  assertEquals(ok("5k EUR"), "no:multiplier");
  assertEquals(ok("5 thousand euros"), "no:multiplier");
});

Deno.test("price parser: a negative amount is not a price, a hyphen that is not a minus is ignored", () => {
  for (const raw of ["-50 USD", "\u221250 USD", "\u201350 EUR", "-$50", "$-50", "USD -50", "-4,800 EUR", "Our limit is -50 USD.", "minus 50 USD", "negative 50 euros"]) {
    assertEquals(ok(raw), "no:negative", raw);
  }
  assertEquals(ok("- 50 USD"), "50 USD"); // a list dash
  assertEquals(ok("USD-50"), "50 USD"); // a separator after a letter
  assertEquals(ok("max.-price: 50 USD"), "50 USD");
  assertEquals(ok("4800 EUR - all in"), "4800 EUR");
  assertEquals(ok("4000-5000 EUR"), "no:several_numbers"); // still a range
  assertEquals(ok("4000 -5000 EUR"), "no:several_numbers");
  assertEquals(comparePrices(parsePrice("-50 USD"), parsePrice("40 USD")), { outcome: "unknown", reason: "buyer_negative" });
  assertEquals(comparePrices(parsePrice("60 USD"), parsePrice("-50 USD")), { outcome: "unknown", reason: "seller_negative" });
});

Deno.test("price comparison: overlap, no_overlap, unknown on mismatched currencies or a missing side", () => {
  assertEquals(comparePrices(parsePrice("4,800 EUR"), parsePrice("3 950 €")), { outcome: "overlap" });
  assertEquals(comparePrices(parsePrice("4,800 EUR"), parsePrice("4800 EUR")), { outcome: "overlap" }); // equal is an overlap
  assertEquals(comparePrices(parsePrice("1200 USD"), parsePrice("$2,500")), { outcome: "no_overlap" });
  assertEquals(comparePrices(parsePrice("4800 EUR"), parsePrice("3000 USD")), { outcome: "unknown", reason: "currency_mismatch" });
  assertEquals(comparePrices(parsePrice("unknown"), parsePrice("3000 USD")), { outcome: "unknown", reason: "buyer_unknown" });
  assertEquals(comparePrices(parsePrice("3000 USD"), parsePrice("1-2 USD")), { outcome: "unknown", reason: "seller_several_numbers" });
  assertEquals([mentionsMoney("A written seo report."), mentionsMoney("Paid 300 EUR up front."), mentionsMoney("Within the budget.")], [false, true, true]);
});
