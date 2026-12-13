const inrIntegerFormatter = new Intl.NumberFormat("en-IN");

/**
 * Format integer paise as INR using Indian digit grouping (e.g. 12345678 -> ₹1,23,456.78)
 * without performing floating-point currency math.
 */
export function formatInrFromPaise(paise: number): string {
  if (
    typeof paise !== "number" ||
    !Number.isFinite(paise) ||
    !Number.isSafeInteger(paise)
  ) {
    return "₹0.00";
  }

  const isNegative = paise < 0;
  const absPaise = Math.abs(paise);
  const remainderPaise = absPaise % 100;
  const wholeRupees = (absPaise - remainderPaise) / 100;

  const groupedRupees = inrIntegerFormatter.format(wholeRupees);
  const paiseDigits = String(remainderPaise).padStart(2, "0");

  return `${isNegative ? "-" : ""}₹${groupedRupees}.${paiseDigits}`;
}
