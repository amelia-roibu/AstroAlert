import { Link, useSearchParams } from "react-router-dom";

export const PAGE_SIZE = 50;

/** The page number from the address (?page=2), starting with 1. */
export function usePage(): number {
  const [address] = useSearchParams();
  const page = address.get("page") ?? "";
  return /^[1-9]\d{0,6}$/.test(page) ? Number(page) : 1;
}

interface PagerProps {
  page: number;
  total: number;
  /** While loading, total can still be that of the list with other filters. */
  isLoading?: boolean;
}

export function Pager({ page, total, isLoading = false }: PagerProps) {
  const [address] = useSearchParams();
  // filtrele din adresa raman
  const to = (target: number) => {
    const next = new URLSearchParams(address);
    next.set("page", String(target));
    return `?${next}`;
  };
  const last = Math.max(1, Math.ceil(total / PAGE_SIZE));
  if (page > last) {
    if (isLoading) return null;
    return (
      <p>
        This page is empty. <Link to={to(1)}>Go to the first page</Link>
      </p>
    );
  }
  if (last === 1) return null;
  return (
    <nav aria-label="Pages">
      {page > 1 && <Link to={to(page - 1)}>Previous</Link>}
      <span>
        Page {page} of {last}
      </span>
      {page < last && <Link to={to(page + 1)}>Next</Link>}
    </nav>
  );
}
