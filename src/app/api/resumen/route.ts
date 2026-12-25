import { connection } from "next/server";
import { buildClaudeSummary, loadClaudeFeed } from "@/lib/claude-feed";

export async function GET() {
  await connection();

  try {
    const data = await loadClaudeFeed();
    return new Response(buildClaudeSummary(data), {
      headers: {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-store",
        "Access-Control-Allow-Origin": "*",
      },
    });
  } catch (error) {
    return new Response(
      error instanceof Error ? `Error: ${error.message}\n` : "Error generando resumen\n",
      { status: 500, headers: { "Content-Type": "text/plain; charset=utf-8" } },
    );
  }
}
