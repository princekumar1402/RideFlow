import { Car } from "lucide-react";
import { Link } from "react-router-dom";

export function LandingFooter() {
  return (
    <footer
      id="contact"
      className="scroll-mt-20 border-t border-neutral-800 bg-[#111827] text-neutral-300"
    >
      <div className="mx-auto max-w-7xl px-4 py-12 sm:px-6 lg:px-8 lg:py-16">
        <div className="grid grid-cols-1 gap-10 md:grid-cols-2 lg:grid-cols-4">
          {/* Brand column */}
          <div className="space-y-4">
            <Link
              to="/"
              className="inline-flex items-center gap-2.5 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FACC15] rounded-lg"
            >
              <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[#FACC15] text-[#111827]">
                <Car className="h-5 w-5" aria-hidden="true" />
              </span>
              <span className="text-xl font-bold tracking-tight text-white">
                Ride<span className="text-[#FACC15]">Flow</span>
              </span>
            </Link>
            <p className="max-w-xs text-sm leading-6 text-neutral-400">
              Fast, reliable, and transparent ride-hailing connecting passengers
              with verified drivers across your city.
            </p>
          </div>

          {/* Explore */}
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wider text-white">
              Platform
            </h2>
            <ul className="mt-4 space-y-2.5 text-sm">
              <li>
                <a
                  href="#about"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  About
                </a>
              </li>
              <li>
                <a
                  href="#safety"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Safety
                </a>
              </li>
              <li>
                <a
                  href="#services"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Services
                </a>
              </li>
              <li>
                <Link
                  to="/passenger/book"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Book a Ride
                </Link>
              </li>
              <li>
                <Link
                  to="/register?role=driver"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Become a Driver
                </Link>
              </li>
            </ul>
          </div>

          {/* Contact & Support */}
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wider text-white">
              Contact &amp; Account
            </h2>
            <p className="mt-4 text-sm leading-6 text-neutral-400">
              Ride updates, account help, and notifications are available inside
              your RideFlow workspace after signing in.
            </p>
            <ul className="mt-3 space-y-2 text-sm">
              <li>
                <Link
                  to="/login"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Sign In
                </Link>
              </li>
              <li>
                <Link
                  to="/forgot-password"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Reset Password
                </Link>
              </li>
              <li>
                <Link
                  to="/verify-email"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  Verify Email
                </Link>
              </li>
              <li>
                <Link
                  to="/health"
                  className="text-neutral-400 transition-colors hover:text-[#FACC15]"
                >
                  System Status
                </Link>
              </li>
            </ul>
          </div>

          {/* Legal */}
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wider text-white">
              Legal
            </h2>
            <ul className="mt-4 space-y-2.5 text-sm text-neutral-400">
              <li className="flex flex-col gap-0.5">
                <span className="font-medium text-neutral-300">
                  Terms and Conditions
                </span>
                <span className="text-xs text-neutral-500">
                  Published page coming soon
                </span>
              </li>
              <li className="flex flex-col gap-0.5">
                <span className="font-medium text-neutral-300">
                  Privacy Policy
                </span>
                <span className="text-xs text-neutral-500">
                  Published page coming soon
                </span>
              </li>
            </ul>
          </div>
        </div>

        <div className="mt-12 flex flex-col items-start justify-between gap-3 border-t border-neutral-800 pt-8 text-xs text-neutral-500 sm:flex-row sm:items-center">
          <p>&copy; 2027 RideFlow. All rights reserved.</p>
          <p>
            Admin operator?{" "}
            <Link
              to="/admin/login"
              className="text-neutral-400 underline-offset-4 transition-colors hover:text-[#FACC15] hover:underline"
            >
              Admin Console
            </Link>
          </p>
        </div>
      </div>
    </footer>
  );
}
