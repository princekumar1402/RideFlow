export interface LocationPreset {
  id: string;
  label: string;
  address: string;
  latitude: number;
  longitude: number;
}

export const BENGALURU_LOCATION_PRESETS: readonly LocationPreset[] = [
  {
    id: "indiranagar",
    label: "Indiranagar 100ft Rd",
    address: "Indiranagar 100ft Rd, Bengaluru",
    latitude: 12.9784,
    longitude: 77.6408,
  },
  {
    id: "mg-road",
    label: "MG Road Metro",
    address: "MG Road Metro Station, Bengaluru",
    latitude: 12.9756,
    longitude: 77.6066,
  },
  {
    id: "koramangala",
    label: "Koramangala 4th Block",
    address: "Koramangala 4th Block, Bengaluru",
    latitude: 12.9352,
    longitude: 77.6245,
  },
  {
    id: "whitefield",
    label: "Whitefield ITPL",
    address: "ITPL Main Rd, Whitefield, Bengaluru",
    latitude: 12.985,
    longitude: 77.7366,
  },
  {
    id: "airport",
    label: "Kempegowda Intl Airport",
    address: "Kempegowda International Airport, Bengaluru",
    latitude: 13.1986,
    longitude: 77.7066,
  },
];
