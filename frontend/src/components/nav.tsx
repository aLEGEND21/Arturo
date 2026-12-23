"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import useSWR from "swr";
import { Me, api, fetcher } from "@/lib/api";
import { buttonClass } from "@/lib/ui";
import { cn } from "@/lib/utils";
import { ServerIcon, Skeleton } from "./industry";
import { McpDialog } from "./mcp-dialog";
import { ThemeToggle } from "./theme-toggle";

// Tighter than a standalone button: the nav is a compact strip. Labels stay
// visible on phones too; an icon alone doesn't say what the button does.
// The theme toggle and the MCP button are the exceptions, icons only.
const navButton = "py-[5.1px] px-[10.2px] phone:px-[6.8px]";

export function Nav() {
  // The login page has no session, so nothing here would load; render
  // nothing rather than a bar full of placeholders (and no 401 bounces).
  const onLogin = usePathname() === "/login";
  const { data: me, error: meError } = useSWR<Me>(onLogin ? null : "/api/auth/me", fetcher);
  const [mcpOpen, setMcpOpen] = useState(false);
  if (onLogin) return null;

  async function logout() {
    try {
      await api("/api/auth/logout", "POST");
    } finally {
      // Full navigation so the SWR caches from this session are dropped.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.href = "/login";
    }
  }

  return (
    <header className="border-b border-divider">
      {/* Horizontal padding matches the dashboard grid gutter so the brand
          and buttons line up with the column edges below. */}
      <div className="mx-auto flex w-full max-w-[1280px] items-center gap-[13.6px] px-page py-[13.6px]">
        <Link
          href="/"
          className="mr-auto font-heading text-[14px] font-semibold tracking-[0.06em] text-inherit no-underline hover:text-accent"
        >
          DASHBOARD
        </Link>
        <button
          type="button"
          // Same square as the theme toggle beside it.
          className={buttonClass({ variant: "secondary", className: "size-[29px] p-0" })}
          onClick={() => setMcpOpen(true)}
          aria-haspopup="dialog"
          aria-label="MCP server: connect Arturo to Claude"
          title="Connect Arturo to Claude"
        >
          <ServerIcon />
        </button>
        <ThemeToggle />
        {me ? (
          <button
            type="button"
            className={buttonClass({ variant: "secondary", className: navButton })}
            onClick={logout}
            aria-label={`Signed in as ${me.display_name}. Sign out`}
            title={`Signed in as @${me.username} — click to sign out`}
          >
            {me.avatar_url ? (
              // eslint-disable-next-line @next/next/no-img-element -- Discord CDN, tiny, no optimisation needed
              <img src={me.avatar_url} alt="" width={16} height={16} className="rounded-full" />
            ) : (
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="8" r="4" />
                <path d="M4 21c0-4 3.6-7 8-7s8 3 8 7" />
              </svg>
            )}
            <span>Sign out</span>
          </button>
        ) : !meError ? (
          // Holds the button's place, so the icons don't slide left when the
          // account loads. The hidden label gives it the button's own size.
          <span
            aria-hidden="true"
            className={cn(
              buttonClass({ variant: "secondary", className: navButton }),
              "relative cursor-default border-transparent text-transparent hover:bg-transparent active:bg-transparent"
            )}
          >
            <Skeleton className="absolute inset-0" />
            <span className="size-4" />
            <span>Sign out</span>
          </span>
        ) : null}
      </div>
      {mcpOpen ? <McpDialog onClose={() => setMcpOpen(false)} /> : null}
    </header>
  );
}
