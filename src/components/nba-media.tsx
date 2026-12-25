"use client";

import Image from "next/image";
import { useState } from "react";

export function teamLogoUrl(teamId: number): string {
  return `https://cdn.nba.com/logos/nba/${teamId}/primary/L/logo.svg`;
}

export function playerHeadshotUrl(playerId: number): string {
  return `https://cdn.nba.com/headshots/nba/latest/260x190/${playerId}.png`;
}

function initials(name: string): string {
  return name
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toUpperCase();
}

export function TeamLogo({
  teamId,
  abbreviation,
  size = 56,
  className = "",
}: {
  teamId: number;
  abbreviation: string;
  size?: number;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);

  if (failed) {
    return (
      <span
        className={`team-logo-fallback ${className}`}
        style={{ width: size, height: size }}
      >
        {abbreviation}
      </span>
    );
  }

  return (
    <span
      className={`team-logo ${className}`}
      style={{ width: size, height: size }}
    >
      <Image
        src={teamLogoUrl(teamId)}
        alt={`Logo de ${abbreviation}`}
        width={size}
        height={size}
        sizes={`${size}px`}
        onError={() => setFailed(true)}
      />
    </span>
  );
}

export function PlayerHeadshot({
  playerId,
  name,
  size = 72,
  className = "",
}: {
  playerId: number;
  name: string;
  size?: number;
  className?: string;
}) {
  const [failed, setFailed] = useState(false);

  if (failed) {
    return (
      <span
        className={`player-headshot-fallback ${className}`}
        style={{ width: size, height: size }}
      >
        {initials(name)}
      </span>
    );
  }

  return (
    <span
      className={`player-headshot ${className}`}
      style={{ width: size, height: size }}
    >
      <Image
        src={playerHeadshotUrl(playerId)}
        alt={`Foto de ${name}`}
        width={260}
        height={190}
        sizes={`${size}px`}
        onError={() => setFailed(true)}
      />
    </span>
  );
}
