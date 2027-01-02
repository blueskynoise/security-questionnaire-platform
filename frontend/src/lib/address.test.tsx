import { act, fireEvent, render, screen } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { expect, it } from "vitest";
import { useAddress } from "./address";

let change: ReturnType<typeof useAddress>[1];
function Probe() {
  const [params, put] = useAddress();
  change = put;
  return <output>{params.toString()}</output>;
}

it("keeps both of two changes made in the same moment", () => {
  render(
    <MemoryRouter initialEntries={["/x?new=1&q=backup"]}>
      <Probe />
    </MemoryRouter>,
  );
  act(() => {
    change({ new: null });
    change({ item: "kn-1" });
  });
  expect(screen.getByRole("status")).toHaveTextContent("q=backup&item=kn-1");
  act(() => change({ q: null }));
  expect(screen.getByRole("status")).toHaveTextContent("item=kn-1");
});

it("leaves the address alone once its page is gone, and says so", () => {
  const Where = () => <p>{useLocation().pathname + useLocation().search}</p>;
  render(
    <MemoryRouter initialEntries={["/x"]}>
      <Link to="/y?item=kn-9">Go</Link>
      <Where />
      <Routes>
        <Route path="/x" element={<Probe />} />
        <Route path="/y" element={null} />
      </Routes>
    </MemoryRouter>,
  );
  let applied;
  act(() => void (applied = change({ topic: "t1" })));
  expect(applied).toBe(true);
  fireEvent.click(screen.getByRole("link", { name: "Go" }));
  act(() => void (applied = change({ topic: "t2" })));
  expect(applied).toBe(false);
  expect(screen.getByText("/y?item=kn-9")).toBeInTheDocument();
});
