import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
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
