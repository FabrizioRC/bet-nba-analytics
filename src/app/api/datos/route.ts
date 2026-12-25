import { connection } from "next/server";
import { loadClaudeFeed } from "@/lib/claude-feed";

export async function GET() {
  await connection();

  try {
    const data = await loadClaudeFeed();
    return Response.json(data, {
      headers: {
        "Cache-Control": "no-store",
        "Access-Control-Allow-Origin": "*",
      },
    });
  } catch (error) {
    return Response.json(
      {
        status: "error",
        message: error instanceof Error ? error.message : "Error generando datos",
      },
      { status: 500, headers: { "Cache-Control": "no-store" } },
    );
  }
}
