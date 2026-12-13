// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

#ifndef QUALIFICATION_HEADER
#define QUALIFICATION_HEADER
struct security_policy
{
    unsigned maximum_payload;
    unsigned admission_slots;
    const char *certificate;
    const char *hostname;
    unsigned connect_timeout;
    unsigned response_timeout;
};
int validate_policy(const struct security_policy *policy, const char *hostname);
int parse_certificate(const char *pem, unsigned length, unsigned *consumed);
#endif
