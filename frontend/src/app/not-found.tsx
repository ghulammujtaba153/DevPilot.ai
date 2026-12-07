import Link from "next/link";

export default function NotFound() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-3 px-4 text-center">
      <div className="text-5xl font-semibold text-muted">404</div>
      <p className="text-sm text-muted">This page doesn&apos;t exist.</p>
      <Link href="/dashboard" className="link text-sm">Go to the dashboard</Link>
    </main>
  );
}
