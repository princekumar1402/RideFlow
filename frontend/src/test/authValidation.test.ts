import { AxiosError, AxiosHeaders, type InternalAxiosRequestConfig } from "axios";
import { describe, expect, it } from "vitest";
import {
  E164_PHONE_REGEX,
  LOGIN_PASSWORD_MIN_LENGTH,
  PASSWORD_MAX_LENGTH,
  REGISTER_PASSWORD_MIN_LENGTH,
  extractApiErrorMessage,
  loginSchema,
  profileCompletionSchema,
  registerSchema,
} from "@/lib/validation";

describe("Authentication validation schemas", () => {
  it("enforces login password length between 6 and 128 characters", () => {
    expect(
      loginSchema.safeParse({
        email: "Passenger@RideFlow.IN ",
        password: "short",
      }).success
    ).toBe(false);

    const ok = loginSchema.safeParse({
      email: "Passenger@RideFlow.IN ",
      password: "a".repeat(LOGIN_PASSWORD_MIN_LENGTH),
    });
    expect(ok.success).toBe(true);
    if (ok.success) {
      expect(ok.data.email).toBe("passenger@rideflow.in");
    }

    expect(
      loginSchema.safeParse({
        email: "user@rideflow.in",
        password: "a".repeat(PASSWORD_MAX_LENGTH + 1),
      }).success
    ).toBe(false);
  });

  it("enforces registration password length (8-128) and E.164 phone format", () => {
    expect(E164_PHONE_REGEX.test("+919845012345")).toBe(true);
    expect(E164_PHONE_REGEX.test("9845012345")).toBe(false);
    expect(E164_PHONE_REGEX.test("+09845012345")).toBe(false);

    // 7-char password allowed on login must fail registration (min 8)
    const tooShort = registerSchema.safeParse({
      role: "passenger",
      full_name: "Ananya Sharma",
      phone_number: "+919845012345",
      email: "ananya@rideflow.in",
      password: "1234567",
    });
    expect(tooShort.success).toBe(false);

    const invalidPhone = registerSchema.safeParse({
      role: "driver",
      full_name: "Vikram Rao",
      phone_number: "9845012345",
      email: "vikram@rideflow.in",
      password: "a".repeat(REGISTER_PASSWORD_MIN_LENGTH),
    });
    expect(invalidPhone.success).toBe(false);

    const valid = registerSchema.safeParse({
      role: "driver",
      full_name: "  Vikram Rao  ",
      phone_number: "+919845012345",
      email: "VIKRAM@RideFlow.in",
      password: "a".repeat(PASSWORD_MAX_LENGTH),
    });
    expect(valid.success).toBe(true);
    if (valid.success) {
      expect(valid.data.full_name).toBe("Vikram Rao");
      expect(valid.data.email).toBe("vikram@rideflow.in");
    }

    expect(
      registerSchema.safeParse({
        role: "passenger",
        full_name: "Vikram Rao",
        phone_number: "+919845012345",
        email: "vikram@rideflow.in",
        password: "a".repeat(PASSWORD_MAX_LENGTH + 1),
      }).success
    ).toBe(false);

    expect(
      profileCompletionSchema.safeParse({
        full_name: "Ananya Sharma",
        phone_number: "+14155552671",
      }).success
    ).toBe(true);
  });

  it("extracts string and FastAPI array validation details", () => {
    const config = { headers: new AxiosHeaders() } as InternalAxiosRequestConfig;
    const strErr = new AxiosError(
      "Conflict",
      "ERR_BAD_REQUEST",
      config,
      null,
      {
        status: 409,
        statusText: "Conflict",
        headers: {},
        config,
        data: { detail: "An account with this email already exists." },
      }
    );
    expect(extractApiErrorMessage(strErr)).toBe(
      "An account with this email already exists."
    );

    const arrayErr = new AxiosError(
      "Validation",
      "ERR_BAD_REQUEST",
      config,
      null,
      {
        status: 422,
        statusText: "Unprocessable Entity",
        headers: {},
        config,
        data: {
          detail: [{ loc: ["body", "email"], msg: "Invalid email", type: "value_error" }],
        },
      }
    );
    expect(extractApiErrorMessage(arrayErr)).toBe("Invalid email");
  });
});
