import { useEffect } from "react";

let product = "";
let page = "";
const show = () => (document.title = [page, product].filter(Boolean).join(" · "));

/** The deployment's name, the last part of every tab title. */
export function useProductTitle(name: string) {
  useEffect(() => {
    product = name;
    show();
  }, [name]);
}

export function usePageTitle(title: string) {
  useEffect(() => {
    page = title;
    show();
    return () => {
      if (page === title) page = "";
    };
  }, [title]);
}
