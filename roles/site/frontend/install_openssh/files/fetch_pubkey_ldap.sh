#!/bin/bash

# Fetch user ssh keys in LDAP
# Inspired by this answer http://serverfault.com/a/653793


ldap_search_keys() {
    # Fetching the user SSH pubkey in the LDAP directory
    ldapsearch -x '(&(objectClass=posixAccount)(uid='"$1"'))' 'sshPublicKey'
}


wrap_multilines() {
    # Wrap public keys lines on the same line

    # sshPublicKey: ssh-rsa AAAAB3Nza...
    #  ... user@host

    # Always handling lines aftear reading the next line
    #  - First line: put it in the buffer (empty line in buffer, don't exchange)
    #  - Other lines: exchange the current line with the buffer
    #  - Lines with a space in front: Append to buffer and delete
    # Remove new line and first space characters in pattern buffer
    sed -e '1 {h;d}
            /^ / !x
            /^ / {H;d}
            s/\n *//g'
}


select_keys() {
    sed -n -e 's/sshPublicKey:[ ]\?//gp'
}


# Ldapsearch can encrypt keys with a space or newline at the end in base64
# Detect and decode them
clean_base64_keys() {
    # Decode lines with base64 input
    # Start with ': '
    local line
    while read line
    do
        if [[ ${line} == :* ]]
        then
            line=$(echo ${line} | sed -n -e 's/^: //gp' | base64 -d)
        fi
        echo ${line}
    done
}


# When the correct key is found sshd does not read whole output.
# So a echo script generates a SIGPIPE and has exit code of 141.
# Just silent this case as it beraks authentication.
exit_handle_sigpipe() {
    local ret=$1
    if [[ $ret -eq 141 ]]
    then
        exit 0
    else
        exit $ret
    fi
}


USERNAME="$1"
ldap_search_keys "$USERNAME" | wrap_multilines | select_keys | clean_base64_keys

exit_handle_sigpipe $?
