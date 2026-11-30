import "@testing-library/jest-dom";
import { configure } from "@testing-library/react";

// waitFor/findBy* default to a 1s budget. Under CPU contention (vitest runs one
// worker per core, jsdom is slow to boot, and the first render of a file pays
// for cold module transforms) that budget was exceeded at random, e.g.
// MediaItemsManager's first test failed when three runs shared the machine.
// A longer ceiling costs nothing when the condition is met early.
configure({ asyncUtilTimeout: 5000 });
