import { CodeBlock } from "@/components/ui/code-block";
import { InlineCode } from "@/components/ui/inline-code";
import { StatusDot } from "@/components/ui/status-dot";

const EXAMPLE_CODE = [
  "def order_total(order: Order) -> Decimal:",
  '    """Sum item prices, then apply discount and tax."""',
  "    subtotal = sum(i.price * i.qty for i in order.items)",
  "    discount = apply_discount(order, subtotal)",
  "    taxed = (subtotal - discount) * (1 + TAX_RATE)",
  '    return taxed.quantize(Decimal("0.01"))',
].join("\n");

/** A fixed example of a question, an answer with citations and the code it points to. */
export function ExamplePanel() {
  return (
    <section
      aria-label="Example answer"
      className="rounded-control border border-ink bg-paper"
    >
      <div className="flex items-center justify-between border-b border-rule px-5 py-3 font-mono text-sm text-muted">
        <span>example/sample</span>
        <span>Chat</span>
      </div>
      <div className="px-5 py-6">
        <p className="font-heading text-section">
          How is an order total calculated?
        </p>
        <p className="mt-5 leading-8">
          It sums each item&apos;s price times quantity, subtracts any coupon
          discount, adds 18% tax and rounds to two decimals{" "}
          <InlineCode cited>app/service.py:L8-L13</InlineCode>. The discount
          comes from <InlineCode>apply_discount</InlineCode>{" "}
          <InlineCode cited>app/service.py:L16-L19</InlineCode>.
        </p>
        <CodeBlock
          code={EXAMPLE_CODE}
          label="Example code, app/service.py lines 8 to 13"
          startLine={8}
          highlight={{ start: 8, end: 13 }}
          className="mt-5"
        />
        <p className="mt-4 text-sm text-muted">
          <StatusDot tone="ok">
            2 citations verified against retrieved code
          </StatusDot>
        </p>
      </div>
    </section>
  );
}
