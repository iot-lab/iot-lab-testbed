# LoRA admission rule: accept job submission with LoRa resources
# only if you are member of LoRa group

# uncomment these lines if you want to debug 
#open(OUTPUT, '>>/var/lib/oar/output.txt') or die "Couldn't open file";
#print OUTPUT YAML::Dump($ref_resource_list);
#close(OUTPUT);

# Add rule:  oaradmissionrules -n -r /etc/oar/<rule_name>.pl -P 100
# View rule: oaradmissionrules -s <rule_id> -f
# Edit rule: oaradmissionrules -m <rule_id> -e
# De/Activate rule: oaradmissionrules -m <rule_id> --<disabled|enabled>
# Delete rule: oaradmissionrules -d <rule_id>

# TODO NSCD cache: nscd --invalidate group


use constant false => 0;
use constant true  => 1;
my $lora_resource = "st-lrwan1";
my $lora_group = "lora";
my $lora_user = false;
 

system("id -Gn $user | grep -w $lora_group >/dev/null");
if ($? == 0){
    $lora_user = true;
}


foreach my $mold (@{$ref_resource_list}){
    foreach my $r (@{$mold->[0]}){
        # iotlab-experiment submit -d 20 -l site1,m3,1 -l site1,a8,1
        # $r->{property}
        # --- "(network_address in ('m3-1.site1.example.org',
        #      'a8-1.site1.example.org')) AND type = 'default'"
        # iotlab-experiment submit -d 20 -l 1,archi=m3:at86rf231+site=site1
        # -l 1,archi=a8:at86rf231+site=site1
        # $r->{property} 
        # --- (site='site1' AND archi='m3:at86rf231' AND mobile='0') AND type = 'default'
        # --- (site='site1' AND archi='a8:at86rf231' AND mobile='0') AND type = 'default'
        #print OUTPUT YAML::Dump($r->{property});
        if (($r->{property} =~ m/$lora_resource/) && !$lora_user){
            die("[ADMISSION RULE] Only a member of LoRa group can submit an experiment\n");
        }
    }
}
