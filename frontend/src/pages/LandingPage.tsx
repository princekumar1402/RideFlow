import { useState, type FormEvent } from "react";
import {
  ArrowRight,
  Car,
  CheckCircle2,
  CircleDot,
  Clock,
  CreditCard,
  MapPin,
  MessageSquare,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Users,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { LandingFooter } from "@/components/landing/LandingFooter";
import { LandingNavbar } from "@/components/landing/LandingNavbar";
import { BENGALURU_LOCATION_PRESETS } from "@/lib/passengerPresets";
import type { RideType } from "@/types/passenger";

/**
 * Replaceable public image paths under `frontend/public/images/landing/`.
 * Swap these JPG files in-place to update hero or service artwork without editing code.
 */
const HERO_IMAGE_SRC = "/images/landing/hero-ride.jpg";

interface ServiceCategory {
  rideType: RideType;
  name: string;
  vehicleLabel: string;
  capacity: string;
  description: string;
  imageSrc: string;
}

const SERVICE_CATEGORIES: readonly ServiceCategory[] = [
  {
    rideType: "standard",
    name: "Standard",
    vehicleLabel: "Hatchback & Sedan",
    capacity: "Up to 4 passengers",
    description:
      "Affordable everyday rides for office commutes, errands, and quick trips across town.",
    imageSrc: "/images/landing/service-standard.jpg",
  },
  {
    rideType: "premium",
    name: "Premium",
    vehicleLabel: "Executive Sedan",
    capacity: "Up to 4 passengers",
    description:
      "Spacious, refined sedans for business meetings, comfortable city rides, and longer journeys.",
    imageSrc: "/images/landing/service-premium.jpg",
  },
  {
    rideType: "xl",
    name: "XL",
    vehicleLabel: "SUV & Van",
    capacity: "Up to 6 passengers",
    description:
      "Extra seating and luggage room built for families, groups, and airport transfers.",
    imageSrc: "/images/landing/service-xl.jpg",
  },
];

const SAFETY_FEATURES = [
  {
    icon: UserCheck,
    title: "Verified Drivers & Vehicles",
    description:
      "Every driver completes document KYC verification and vehicle inspection approval before going online.",
  },
  {
    icon: MapPin,
    title: "Live GPS Trip Tracking",
    description:
      "Follow your assigned driver in real time from pickup to drop-off on interactive vector maps.",
  },
  {
    icon: MessageSquare,
    title: "Protected In-Trip Chat",
    description:
      "Coordinate pickups directly with your driver through participant-only real-time trip messaging.",
  },
  {
    icon: ShieldCheck,
    title: "Emergency Contact Profile",
    description:
      "Keep emergency contact details saved in your passenger profile and review full trip history anytime.",
  },
] as const;

const PLATFORM_HIGHLIGHTS = [
  {
    icon: CreditCard,
    title: "Upfront Fare Estimates",
    description:
      "See transparent INR fare estimates before requesting a ride, with online or cash payment support.",
  },
  {
    icon: Clock,
    title: "Fast Smart Dispatch",
    description:
      "Location-aware matching connects your request with nearby available drivers in seconds.",
  },
  {
    icon: Sparkles,
    title: "Built for Riders & Drivers",
    description:
      "Passengers enjoy saved places and live updates while drivers track ride-wise earnings and payouts.",
  },
] as const;

export function LandingPage() {
  const navigate = useNavigate();
  const [pickup, setPickup] = useState("");
  const [dropoff, setDropoff] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [heroImageFailed, setHeroImageFailed] = useState(false);
  const [failedServiceImages, setFailedServiceImages] = useState<
    Partial<Record<RideType, boolean>>
  >({});

  const handleBookRideSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleanedPickup = pickup.trim();
    const cleanedDropoff = dropoff.trim();

    if (!cleanedPickup || !cleanedDropoff) {
      setFormError("Please enter both a pickup location and a drop location.");
      return;
    }

    if (cleanedPickup.toLowerCase() === cleanedDropoff.toLowerCase()) {
      setFormError("Pickup and drop locations must be different.");
      return;
    }

    setFormError(null);

    const pickupPreset = BENGALURU_LOCATION_PRESETS.find(
      (preset) =>
        preset.address.toLowerCase() === cleanedPickup.toLowerCase() ||
        preset.label.toLowerCase() === cleanedPickup.toLowerCase()
    );
    const dropoffPreset = BENGALURU_LOCATION_PRESETS.find(
      (preset) =>
        preset.address.toLowerCase() === cleanedDropoff.toLowerCase() ||
        preset.label.toLowerCase() === cleanedDropoff.toLowerCase()
    );

    const params = new URLSearchParams();
    params.set("pickup", cleanedPickup);
    params.set("dropoff", cleanedDropoff);
    if (pickupPreset) {
      params.set("pickupId", pickupPreset.id);
    }
    if (dropoffPreset) {
      params.set("dropoffId", dropoffPreset.id);
    }

    // ProtectedRoute automatically routes unauthenticated users through /login
    // and preserves this /passenger/book destination & query string after sign-in.
    navigate(`/passenger/book?${params.toString()}`);
  };

  return (
    <div className="flex min-h-screen flex-col bg-white text-[#111827]">
      <LandingNavbar />

      <main className="flex-1">
        {/* Hero Section */}
        <section
          id="home"
          className="scroll-mt-16 overflow-x-clip bg-[#F3F4F6]"
        >
          <div className="mx-auto grid max-w-7xl grid-cols-1 items-center gap-10 px-4 py-12 sm:px-6 sm:py-16 lg:grid-cols-12 lg:gap-12 lg:px-8 lg:py-20">
            {/* Left column: Headline + Booking Form */}
            <div className="lg:col-span-6">
              <div className="inline-flex items-center gap-2 rounded-full border border-neutral-200 bg-white px-3.5 py-1.5 text-xs font-semibold text-[#111827] shadow-sm">
                <span className="h-2 w-2 rounded-full bg-[#FACC15]" aria-hidden="true" />
                Ride-hailing made simple
              </div>

              <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-[#111827] sm:text-5xl lg:text-[54px] lg:leading-[1.08]">
                Your Ride,{" "}
                <span className="relative inline-block">
                  <span className="relative z-10">Your Way.</span>
                  <span
                    aria-hidden="true"
                    className="absolute bottom-1 left-0 -z-0 h-3 w-full rounded-sm bg-[#FACC15]/80 sm:h-3.5"
                  />
                </span>
              </h1>

              <p className="mt-4 max-w-xl text-base leading-7 text-neutral-600 sm:text-lg">
                Fast, reliable and affordable rides at your doorstep.
              </p>

              {/* Booking card */}
              <form
                onSubmit={handleBookRideSubmit}
                noValidate
                className="mt-7 max-w-lg rounded-2xl border border-neutral-200/90 bg-white p-5 shadow-md sm:p-6"
              >
                <div className="space-y-3.5">
                  <div>
                    <label
                      htmlFor="hero-pickup"
                      className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-neutral-600"
                    >
                      Pickup location
                    </label>
                    <div className="relative">
                      <CircleDot
                        className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#111827]"
                        aria-hidden="true"
                      />
                      <input
                        id="hero-pickup"
                        type="text"
                        list="rideflow-location-presets"
                        autoComplete="off"
                        value={pickup}
                        onChange={(e) => {
                          setPickup(e.target.value);
                          if (formError) setFormError(null);
                        }}
                        placeholder="Enter pickup location"
                        className="h-12 w-full rounded-xl border border-neutral-300 bg-neutral-50 pl-10 pr-4 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:border-[#111827] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#FACC15]"
                      />
                    </div>
                  </div>

                  <div>
                    <label
                      htmlFor="hero-dropoff"
                      className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-neutral-600"
                    >
                      Drop location
                    </label>
                    <div className="relative">
                      <MapPin
                        className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#CA8A04]"
                        aria-hidden="true"
                      />
                      <input
                        id="hero-dropoff"
                        type="text"
                        list="rideflow-location-presets"
                        autoComplete="off"
                        value={dropoff}
                        onChange={(e) => {
                          setDropoff(e.target.value);
                          if (formError) setFormError(null);
                        }}
                        placeholder="Enter drop location"
                        className="h-12 w-full rounded-xl border border-neutral-300 bg-neutral-50 pl-10 pr-4 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:border-[#111827] focus:bg-white focus:outline-none focus:ring-2 focus:ring-[#FACC15]"
                      />
                    </div>
                  </div>

                  <datalist id="rideflow-location-presets">
                    {BENGALURU_LOCATION_PRESETS.map((preset) => (
                      <option key={preset.id} value={preset.address}>
                        {preset.label}
                      </option>
                    ))}
                  </datalist>
                </div>

                {formError ? (
                  <p
                    role="alert"
                    className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-xs font-medium text-red-700"
                  >
                    {formError}
                  </p>
                ) : null}

                <button
                  type="submit"
                  className="mt-4 inline-flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#FACC15] px-6 text-sm font-bold text-[#111827] shadow-sm transition-all duration-150 hover:bg-[#EAB308] hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-[#111827] focus-visible:ring-offset-2"
                >
                  <span>Book Ride</span>
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </button>

                <p className="mt-3 text-center text-xs text-neutral-500">
                  You&apos;ll sign in or create an account before confirming
                  your ride.
                </p>
              </form>

              <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs font-medium text-neutral-600">
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2
                    className="h-4 w-4 text-[#111827]"
                    aria-hidden="true"
                  />
                  Upfront fare estimates
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2
                    className="h-4 w-4 text-[#111827]"
                    aria-hidden="true"
                  />
                  Verified drivers
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2
                    className="h-4 w-4 text-[#111827]"
                    aria-hidden="true"
                  />
                  Live GPS tracking
                </span>
              </div>
            </div>

            {/* Right column: Replaceable Hero Vehicle Asset */}
            <div className="lg:col-span-6">
              <div className="relative overflow-hidden rounded-3xl border border-neutral-200 bg-neutral-100 shadow-lg">
                {heroImageFailed ? (
                  <div className="flex aspect-[4/3] w-full flex-col items-center justify-center gap-3 bg-[#FACC15]/20 p-8 text-center">
                    <div className="flex h-20 w-20 items-center justify-center rounded-2xl bg-[#FACC15] text-[#111827] shadow-sm">
                      <Car className="h-10 w-10" aria-hidden="true" />
                    </div>
                    <p className="text-base font-bold text-[#111827]">
                      RideFlow City Fleet
                    </p>
                    <p className="max-w-xs text-sm text-neutral-600">
                      Standard, Premium, and XL rides ready whenever you need to
                      move.
                    </p>
                  </div>
                ) : (
                  <img
                    src={HERO_IMAGE_SRC}
                    alt="Modern yellow and black bike taxi, auto-rickshaw, and passenger cab ready for pickup in the city"
                    onError={() => setHeroImageFailed(true)}
                    className="aspect-[4/3] w-full object-cover"
                    loading="eager"
                    decoding="sync"
                  />
                )}
              </div>
            </div>
          </div>
        </section>

        {/* Our Services Section */}
        <section
          id="services"
          className="scroll-mt-20 bg-white py-16 sm:py-20 lg:py-24"
        >
          <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-extrabold tracking-tight text-[#111827] sm:text-4xl">
                Our Services
              </h2>
              <div
                aria-hidden="true"
                className="mt-2.5 h-1.5 w-14 rounded-full bg-[#FACC15]"
              />
              <p className="mt-4 text-base text-neutral-600">
                Choose the RideFlow ride category that fits your trip, group
                size, and comfort preference.
              </p>
            </div>

            <div className="mt-10 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3 lg:gap-8">
              {SERVICE_CATEGORIES.map((service) => (
                <Link
                  key={service.rideType}
                  to={`/passenger/book?rideType=${service.rideType}`}
                  className="group flex flex-col overflow-hidden rounded-2xl border border-neutral-200 bg-white shadow-sm transition-all duration-200 hover:-translate-y-1 hover:border-[#FACC15] hover:shadow-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-[#111827] focus-visible:ring-offset-2 sm:last:col-span-2 sm:last:mx-auto sm:last:w-full sm:last:max-w-[calc(50%-0.75rem)] lg:last:col-span-1 lg:last:max-w-none"
                >
                  <div className="relative overflow-hidden bg-[#F8FAFC]">
                    {failedServiceImages[service.rideType] ? (
                      <div className="flex aspect-[16/10] w-full items-center justify-center bg-[#F8FAFC] text-[#111827]">
                        <Car className="h-14 w-14 text-neutral-400" aria-hidden="true" />
                      </div>
                    ) : (
                      <img
                        src={service.imageSrc}
                        alt={`${service.name} ride category (${service.vehicleLabel})`}
                        onError={() =>
                          setFailedServiceImages((prev) => ({
                            ...prev,
                            [service.rideType]: true,
                          }))
                        }
                        className="aspect-[16/10] w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
                        loading="eager"
                        decoding="sync"
                      />
                    )}
                    <span className="absolute right-3 top-3 inline-flex items-center gap-1 rounded-full bg-white/95 px-2.5 py-1 text-xs font-semibold text-[#111827] shadow-sm">
                      <Users className="h-3.5 w-3.5" aria-hidden="true" />
                      {service.capacity}
                    </span>
                  </div>

                  <div className="flex flex-1 flex-col p-6">
                    <div className="flex items-baseline justify-between gap-2">
                      <h3 className="text-xl font-bold text-[#111827]">
                        {service.name}
                      </h3>
                      <span className="text-xs font-medium text-neutral-500">
                        {service.vehicleLabel}
                      </span>
                    </div>
                    <p className="mt-2.5 flex-1 text-sm leading-6 text-neutral-600">
                      {service.description}
                    </p>
                    <div className="mt-5 inline-flex items-center gap-1.5 text-sm font-bold text-[#111827] transition-colors group-hover:text-[#CA8A04]">
                      <span>Book {service.name}</span>
                      <ArrowRight
                        className="h-4 w-4 transition-transform duration-150 group-hover:translate-x-1"
                        aria-hidden="true"
                      />
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          </div>
        </section>

        {/* About Us Section */}
        <section
          id="about"
          className="scroll-mt-20 border-y border-neutral-200 bg-[#F8FAFC] py-16 sm:py-20"
        >
          <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-extrabold tracking-tight text-[#111827] sm:text-4xl">
                About RideFlow
              </h2>
              <div
                aria-hidden="true"
                className="mt-2.5 h-1.5 w-14 rounded-full bg-[#FACC15]"
              />
              <p className="mt-4 text-base leading-7 text-neutral-600">
                RideFlow brings reliable city mobility, transparent pricing, and
                real-time trip coordination into one clean platform for both
                passengers and drivers.
              </p>
            </div>

            <div className="mt-10 grid grid-cols-1 gap-6 md:grid-cols-3">
              {PLATFORM_HIGHLIGHTS.map(({ icon: Icon, title, description }) => (
                <div
                  key={title}
                  className="rounded-2xl border border-neutral-200 bg-white p-6 shadow-sm"
                >
                  <div className="inline-flex h-11 w-11 items-center justify-center rounded-xl bg-[#FACC15] text-[#111827]">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 text-lg font-bold text-[#111827]">
                    {title}
                  </h3>
                  <p className="mt-2 text-sm leading-6 text-neutral-600">
                    {description}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Safety Section */}
        <section
          id="safety"
          className="scroll-mt-20 bg-white py-16 sm:py-20 lg:py-24"
        >
          <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-extrabold tracking-tight text-[#111827] sm:text-4xl">
                Safety for All
              </h2>
              <div
                aria-hidden="true"
                className="mt-2.5 h-1.5 w-14 rounded-full bg-[#FACC15]"
              />
              <p className="mt-4 text-base leading-7 text-neutral-600">
                From verified driver onboarding to live location updates and
                in-trip messaging, safety features are built into every journey.
              </p>
            </div>

            <div className="mt-10 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
              {SAFETY_FEATURES.map(({ icon: Icon, title, description }) => (
                <div
                  key={title}
                  className="rounded-2xl border border-neutral-200 bg-[#F8FAFC] p-6 transition-shadow duration-200 hover:shadow-md"
                >
                  <div className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-[#111827] text-[#FACC15]">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 text-base font-bold text-[#111827]">
                    {title}
                  </h3>
                  <p className="mt-2 text-sm leading-6 text-neutral-600">
                    {description}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Passenger & Driver Cards Section */}
        <section className="bg-[#F3F4F6] py-16 sm:py-20">
          <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
            <div className="grid grid-cols-1 gap-6 md:grid-cols-2 lg:gap-8">
              {/* Passenger Card */}
              <div className="flex flex-col justify-between rounded-3xl border border-neutral-200 bg-white p-8 shadow-sm transition-shadow duration-200 hover:shadow-md sm:p-10">
                <div>
                  <span className="inline-flex items-center rounded-full bg-[#FACC15]/25 px-3 py-1 text-xs font-bold uppercase tracking-wider text-[#111827]">
                    Passenger
                  </span>
                  <h2 className="mt-4 text-2xl font-extrabold tracking-tight text-[#111827] sm:text-3xl">
                    Book your next ride
                  </h2>
                  <p className="mt-3 max-w-md text-base text-neutral-600">
                    Travel conveniently with RideFlow.
                  </p>
                </div>
                <div className="mt-8">
                  <Link
                    to="/passenger/book"
                    className="inline-flex h-12 items-center justify-center gap-2 rounded-full bg-[#111827] px-7 text-sm font-bold text-white shadow-sm transition-colors hover:bg-neutral-800 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FACC15] focus-visible:ring-offset-2"
                  >
                    <span>Book a Ride</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                </div>
              </div>

              {/* Driver Card */}
              <div className="flex flex-col justify-between rounded-3xl bg-[#111827] p-8 text-white shadow-md transition-shadow duration-200 hover:shadow-lg sm:p-10">
                <div>
                  <span className="inline-flex items-center rounded-full bg-[#FACC15] px-3 py-1 text-xs font-bold uppercase tracking-wider text-[#111827]">
                    Driver
                  </span>
                  <h2 className="mt-4 text-2xl font-extrabold tracking-tight text-white sm:text-3xl">
                    Drive with RideFlow
                  </h2>
                  <p className="mt-3 max-w-md text-base text-neutral-300">
                    Earn by completing rides.
                  </p>
                </div>
                <div className="mt-8">
                  <Link
                    to="/register?role=driver"
                    className="inline-flex h-12 items-center justify-center gap-2 rounded-full bg-[#FACC15] px-7 text-sm font-bold text-[#111827] shadow-sm transition-colors hover:bg-[#EAB308] focus:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-[#111827]"
                  >
                    <span>Become a Driver</span>
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </section>
      </main>

      <LandingFooter />
    </div>
  );
}
