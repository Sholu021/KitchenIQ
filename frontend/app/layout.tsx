import type { Metadata } from "next";
import "./globals.css";
import Providers from "./providers";

export const metadata: Metadata = {
  title: "KitchenIQ AI — Smart Restaurant ERP & Predictive Inventory Management",
  description: "KitchenIQ is subscription software for Indian restaurants and cafés, with stock tracking, expiry alerts, recipe costing, waste records and operational analytics.",
  keywords: ["restaurant ERP", "food waste prevention", "FEFO inventory", "recipe costing software", "AI kitchen analytics", "cloud kitchen ERP"],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="antialiased">
        <Providers>
          {children}
        </Providers>
      </body>
    </html>
  );
}

