import { useState } from "react";

// public/logos/<company name, lower case, words joined by "-">.png  e.g. berger.png, bajrang-wire.png, raydean.png
// A company with no logo file shows nothing (the image hides itself when it does not load).
export const logoUrl = (company: string) => {
  const s = company.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  return `/logos/${s === "radian" ? "raydean" : s}.png`;      // "Radian" is the old spelling of Raydean
};

interface Props {
  company?: string | null;
  height?: number;                 // omit: the css of the place it is in decides the size
}

export default function CompanyLogo({ company, height }: Props) {
  const [failed, setFailed] = useState<string | null>(null);
  if (!company || failed === company) return null;
  return (
    <img className="company-logo" src={logoUrl(company)} alt={company} title={company} style={height ? { height } : undefined}
         onError={() => setFailed(company)} />
  );
}
