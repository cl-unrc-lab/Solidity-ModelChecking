int retirar(unsigned int saldo, unsigned int monto)
__CPROVER_ensures(saldo > monto)
{
   __CPROVER_assume(saldo > monto);
    return saldo - monto;
}

int llamador(unsigned int a, unsigned int b) {
    return retirar(a, b);
}
