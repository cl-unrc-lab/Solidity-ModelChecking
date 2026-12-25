pragma solidity >=0.5.0 <0.8.0;

enum ActionChoices2 {
    GoLeft,
    GoRight,
    GoStraight,
    SitStill
}

struct SS {
    ActionChoices2 a;
    uint b;
}

contract Structs {
    struct S {
        uint a;
        uint b;
    }
}
