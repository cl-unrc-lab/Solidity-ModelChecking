
#ifndef GENERIC_ARRAY_H
#define GENERIC_ARRAY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#ifdef HOST_BUILD
#include <assert.h>
#ifndef __CPROVER_assume
#define __CPROVER_assume(c) assert(c)
#endif
#ifndef __CPROVER_assert
#define __CPROVER_assert(c, msg) assert((c) && (msg))
#endif
#endif

#define ARRAY_MAX 4 /* cota del modelo, no de Solidity */

/* Comprueba y corta el camino si falla (evita alarmas secundarias) */
#define ARRAY_CHECK(c, msg)                                                    \
  do {                                                                         \
    __CPROVER_assert((c), (msg));                                              \
    __CPROVER_assume((c));                                                     \
  } while (0)

/* TYPE debe ser UN solo identificador (uint64_t, bool, Point...). Para
 * "unsigned int" o "struct S" hay que hacer un typedef antes. */
#define DEFINE_GENERIC_ARRAY(TYPE)                                             \
  typedef struct TYPE##_Array {                                                \
    TYPE data[ARRAY_MAX];                                                      \
    size_t length;                                                             \
  } TYPE##_Array;                                                              \
                                                                               \
  /* Arreglo vacío, con todos los elementos en cero (valga el tipo que valga) \
   */                                                                          \
  static inline void TYPE##_Array_init(TYPE##_Array *a) {                      \
    memset(a, 0, sizeof *a);                                                   \
  }                                                                            \
                                                                               \
  /* a.push(elem): elem se pasa por VALOR, siempre tiene un valor */           \
  static inline void TYPE##_Array_push(TYPE##_Array *a, TYPE elem) {           \
    __CPROVER_assume(a->length < ARRAY_MAX);                                   \
    a->data[a->length++] = elem;                                               \
  }                                                                            \
                                                                               \
  /* a.push() sin argumento (Solidity >= 0.6): añade un elemento en cero */    \
  static inline TYPE *TYPE##_Array_push_zero(TYPE##_Array *a) {                \
    __CPROVER_assume(a->length < ARRAY_MAX);                                   \
    TYPE *slot = &a->data[a->length++];                                        \
    memset(slot, 0, sizeof(TYPE));                                             \
    return slot;                                                               \
  }                                                                            \
                                                                               \
  /* a.pop(): equivale a delete del elemento quitado */                        \
  static inline void TYPE##_Array_pop(TYPE##_Array *a) {                       \
    ARRAY_CHECK(a->length > 0, "pop() sobre un arreglo vacio");                \
    a->length--;                                                               \
    memset(&a->data[a->length], 0, sizeof(TYPE));                              \
  }                                                                            \
                                                                               \
  /* a[i] lectura */                                                           \
  static inline TYPE TYPE##_Array_get(const TYPE##_Array *a, size_t i) {       \
    ARRAY_CHECK(i < a->length, "indice fuera de rango");                       \
    return a->data[i];                                                         \
  }                                                                            \
                                                                               \
  /* a[i] = v */                                                               \
  static inline void TYPE##_Array_set(TYPE##_Array *a, size_t i, TYPE v) {     \
    ARRAY_CHECK(i < a->length, "indice fuera de rango");                       \
    a->data[i] = v;                                                            \
  }                                                                            \
                                                                               \
  /* new T[](n) */                                                             \
  static inline TYPE##_Array TYPE##_Array_new(size_t n) {                      \
    TYPE##_Array a;                                                            \
    memset(&a, 0, sizeof a);                                                   \
    __CPROVER_assume(n <= ARRAY_MAX);                                          \
    a.length = n;                                                              \
    return a;                                                                  \
  }                                                                            \
                                                                               \
  /* Convierte un arreglo fijo o literal de largo n en un arreglo dinamico */  \
  static inline TYPE##_Array TYPE##_Array_from_fixed(const TYPE *src,          \
                                                     size_t n) {               \
    TYPE##_Array a;                                                            \
    memset(&a, 0, sizeof a);                                                   \
    __CPROVER_assume(n <= ARRAY_MAX);                                          \
    for (size_t i = 0; i < n; i++) {                                           \
      a.data[i] = src[i];                                                      \
    }                                                                          \
    a.length = n;                                                              \
    return a;                                                                  \
  }

#define DEFINE_FIXED_ARRAY(TYPE, N)                                            \
  typedef struct TYPE##_Fixed_##N {                                            \
    TYPE data[N];                                                              \
  } TYPE##_Fixed_##N;                                                          \
                                                                               \
  static inline void TYPE##_Fixed_##N##_init(TYPE##_Fixed_##N *a) {            \
    memset(a, 0, sizeof *a);                                                   \
  }                                                                            \
                                                                               \
  static inline TYPE TYPE##_Fixed_##N##_get(const TYPE##_Fixed_##N *a,         \
                                            size_t i) {                        \
    ARRAY_CHECK(i < (N), "indice fuera de rango");                             \
    return a->data[i];                                                         \
  }                                                                            \
                                                                               \
  static inline void TYPE##_Fixed_##N##_set(TYPE##_Fixed_##N *a, size_t i,     \
                                            TYPE v) {                          \
    ARRAY_CHECK(i < (N), "indice fuera de rango");                             \
    a->data[i] = v;                                                            \
  }                                                                            \
                                                                               \
  /* Util para arreglos anidados (ej. x[2][6] = 42) */                         \
  static inline TYPE *TYPE##_Fixed_##N##_ref(TYPE##_Fixed_##N *a, size_t i) {  \
    ARRAY_CHECK(i < (N), "indice fuera de rango");                             \
    return &a->data[i];                                                        \
  }

#endif /* GENERIC_ARRAY_H */
