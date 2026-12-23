export default function Home() {
  return (
    <main className="flex flex-1 flex-col items-center justify-center bg-zinc-50 px-6 text-center font-sans dark:bg-zinc-950">
      <div className="flex max-w-md flex-col items-center gap-4">
        <span className="rounded-full border border-zinc-200 bg-white px-3.5 py-1 text-xs font-medium tracking-widest text-zinc-600 uppercase shadow-xs dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
          ParcelResQ
        </span>
        <h1 className="text-4xl font-bold tracking-tight text-zinc-900 sm:text-5xl dark:text-zinc-50">
          Coming Soon
        </h1>
        <p className="text-base leading-relaxed text-zinc-600 dark:text-zinc-400">
          We&apos;re building something new. Stay tuned for updates.
        </p>
      </div>
    </main>
  );
}
