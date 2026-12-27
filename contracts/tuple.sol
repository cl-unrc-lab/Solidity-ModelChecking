pragma solidity >=0.5.0 <0.8.0;

contract TupleCalls {
    uint[] array1;
    uint[] array2;

    function test(uint[] memory array) public {
        uint a;
        uint[] storage b = array1;

        // 1. Argumentos que requieren & y *
        (a, array2) = tomaStorageDevuelveMem(array2);
        (a, array2) = tomaMemDevuelveMem(b);

        // 2. Funcion que devuelve storage -> distintos destinos
        (uint a2, uint[] storage s) = devuelveStorage(array2); // declaracion storage
        (a, b) = devuelveStorage(array1); // reasignacion puntero storage
        (a, array2) = devuelveStorage(b); // storage -> estado (copia)
        (uint a3, uint[] memory m) = devuelveStorage(b); // storage -> memory (copia)

        // 3. Huecos (en asignacion y en declaracion)
        (, array2) = tomaStorageDevuelveMem(array2);
        (a, ) = devuelveStorage(array1);
        (, uint[] storage s2) = devuelveStorage(array2);
        (uint soloNum, ) = tomaMemDevuelveMem(b);

        // 4. Swap de punteros storage via llamada
        (b, s) = swapStorage(b, s);

        // 5. Retorno implicito y forwarding
        (a, s) = retornoImplicito();
        // (int x, int y) = forward(2);
    }

    // Argumento storage -> retorno memory (copia en el return)
    function tomaStorageDevuelveMem(
        uint[] storage arr
    ) internal view returns (uint, uint[] memory) {
        return (1, arr);
    }

    // Argumento memory -> retorno memory
    function tomaMemDevuelveMem(
        uint[] memory arr
    ) internal pure returns (uint, uint[] memory) {
        return (2, arr);
    }

    // Retorno storage sin nombre
    function devuelveStorage(
        uint[] storage arr
    ) internal view returns (uint, uint[] storage) {
        return (3, arr);
    }

    // Swap de dos referencias storage
    function swapStorage(
        uint[] storage x,
        uint[] storage y
    ) internal pure returns (uint[] storage, uint[] storage) {
        return (y, x);
    }

    // Retorno nombrado implicito con storage
    function retornoImplicito()
        internal
        view
        returns (uint n, uint[] storage r)
    {
        n = 5;
        r = array2;
    }

    function base(int n) internal pure returns (int x, int y) {
        return (n, n + 1);
    }

    // Forwarding directo de otra llamada que devuelve tupla
    // function forward(int n) internal pure returns (int, int) {
    //     return base(n);
    // }
}
