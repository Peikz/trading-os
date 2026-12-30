import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";
import { forget } from "../kept";

afterEach(forget); // one test's answers are not the next one's
