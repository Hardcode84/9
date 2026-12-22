# SPDX-License-Identifier: Apache-2.0
.bss
.balign 8
ts_key: .zero 8
.text
.globl ts_key_address
ts_key_address:
    leaq ts_key(%rip), %rax
    ret
