import { useState } from "react";
import { Car, Menu, X } from "lucide-react";
import { Link } from "react-router-dom";

const NAV_LINKS = [
  { label: "Home", href: "#home" },
  { label: "About Us", href: "#about" },
  { label: "Safety", href: "#safety" },
  { label: "Contact", href: "#contact" },
] as const;

export function LandingNavbar() {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const closeMenu = () => setMobileMenuOpen(false);

  return (
    <header className="sticky top-0 z-40 w-full border-b border-neutral-200 bg-white/95 backdrop-blur supports-[backdrop-filter]:bg-white/90">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8">
        <Link
          to="/"
          onClick={closeMenu}
          className="inline-flex items-center gap-2.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-neutral-900 focus-visible:ring-offset-2 rounded-lg"
          aria-label="RideFlow home"
        >
          <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[#FACC15] text-[#111827] shadow-sm">
            <Car className="h-5 w-5" aria-hidden="true" />
          </span>
          <span className="text-xl font-bold tracking-tight text-[#111827]">
            Ride<span className="text-[#CA8A04]">Flow</span>
          </span>
        </Link>

        {/* Desktop navigation */}
        <nav
          aria-label="Primary navigation"
          className="hidden items-center gap-1 lg:flex lg:gap-2"
        >
          {NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              className="rounded-lg px-3 py-2 text-sm font-medium text-neutral-700 transition-colors hover:bg-neutral-100 hover:text-[#111827] focus:outline-none focus-visible:ring-2 focus-visible:ring-neutral-900"
            >
              {item.label}
            </a>
          ))}

          <div className="ml-2 flex items-center gap-2 border-l border-neutral-200 pl-3">
            <Link
              to="/login"
              className="rounded-full px-4 py-2 text-sm font-semibold text-[#111827] transition-colors hover:bg-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-neutral-900"
            >
              Login
            </Link>
            <Link
              to="/register"
              className="rounded-full bg-[#111827] px-5 py-2 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FACC15] focus-visible:ring-offset-2"
            >
              Get Started
            </Link>
          </div>
        </nav>

        {/* Mobile & tablet menu trigger */}
        <button
          type="button"
          className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-neutral-200 text-[#111827] transition-colors hover:bg-neutral-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-neutral-900 lg:hidden"
          aria-label={mobileMenuOpen ? "Close navigation menu" : "Open navigation menu"}
          aria-expanded={mobileMenuOpen}
          aria-controls="landing-mobile-menu"
          onClick={() => setMobileMenuOpen((prev) => !prev)}
        >
          {mobileMenuOpen ? (
            <X className="h-5 w-5" aria-hidden="true" />
          ) : (
            <Menu className="h-5 w-5" aria-hidden="true" />
          )}
        </button>
      </div>

      {/* Mobile & tablet navigation drawer */}
      {mobileMenuOpen ? (
        <div
          id="landing-mobile-menu"
          className="border-t border-neutral-200 bg-white px-4 pb-5 pt-3 shadow-lg lg:hidden"
        >
          <nav aria-label="Mobile navigation" className="flex flex-col gap-1">
            {NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                onClick={closeMenu}
                className="rounded-xl px-3 py-2.5 text-base font-medium text-neutral-800 transition-colors hover:bg-neutral-100 hover:text-[#111827]"
              >
                {item.label}
              </a>
            ))}
            <div className="mt-3 flex flex-col gap-2 border-t border-neutral-200 pt-3">
              <Link
                to="/login"
                onClick={closeMenu}
                className="flex h-11 items-center justify-center rounded-full border border-neutral-300 bg-white px-4 text-sm font-semibold text-[#111827] transition-colors hover:bg-neutral-100"
              >
                Login
              </Link>
              <Link
                to="/register"
                onClick={closeMenu}
                className="flex h-11 items-center justify-center rounded-full bg-[#FACC15] px-4 text-sm font-bold text-[#111827] shadow-sm transition-colors hover:bg-[#EAB308]"
              >
                Get Started
              </Link>
            </div>
          </nav>
        </div>
      ) : null}
    </header>
  );
}
