import "./globals.css";
import Navigation from "./navigation";

export const metadata = {
  title: "Core Agent · Operations",
  description: "Monitor agent activity and review generated drafts.",
};

export default function Layout({ children }) {
  return (
    <html lang="en"><body>
      <a className="skip" href="#main">Skip to content</a>
      <Navigation />
      <main id="main" tabIndex="-1">{children}</main>
      <footer>Core Agent <span>/</span> Operations workspace</footer>
    </body></html>
  );
}
