// The first screen of the landing page: what Warmline is, for whom, and the two next steps.
// Text on the left, the chat picture on the right (below the text on phones).
import { ArrowRight } from "lucide-react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { ProductMockup } from "./ProductMockup";

export function Hero() {
  return (
    <section className="mx-auto grid max-w-6xl gap-8 overflow-x-clip px-6 pt-7 pb-14 sm:pt-10 sm:pb-20 lg:grid-cols-[minmax(0,1fr)_24rem] lg:gap-14 lg:pt-16">
      <div>
        <p className="text-sm font-semibold tracking-wide text-primary uppercase">
          AI chat for small businesses
        </p>
        <h1 className="mt-3 text-4xl leading-[1.1] font-semibold text-balance sm:text-5xl lg:text-[3.5rem]">
          Answer questions and book appointments in one chat.
        </h1>
        <p className="mt-4 max-w-xl text-lg text-pretty text-muted-foreground">
          Share a chat link that replies using your FAQs, collects contact details, and offers
          available times.
        </p>
        <div className="mt-6 flex flex-col items-center gap-3 sm:flex-row sm:flex-wrap">
          <Button size="lg" className="w-full sm:w-auto" asChild>
            <Link to="/register">
              Create an account <ArrowRight aria-hidden="true" />
            </Link>
          </Button>
          <Button size="lg" variant="outline" asChild>
            <a href="#how-it-works">See how setup works</a>
          </Button>
        </div>
        <p className="mt-4 text-sm text-muted-foreground">
          Customers confirm before Warmline saves a lead or books a time.
        </p>
      </div>
      <ProductMockup />
    </section>
  );
}
