import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PhoText Local — Raster Text Editor",
  description:
    "Edit text inside raster images offline with local OCR, Otsu ink separation, and OpenCV inpainting.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
